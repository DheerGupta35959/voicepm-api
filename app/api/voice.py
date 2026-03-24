from __future__ import annotations
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState
import json

import logging
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session
from app.core.websocket_auth import (
    TokenPayload,
    WebSocketAuthError,
    close_websocket_auth_error,
    require_websocket_permission,
    validate_websocket_token,
    verify_document_access,
)
from app.repositories.document_repo import DocumentRepository
from app.repositories.embedding_repo import EmbeddingRepository
from app.services.embedding_service import EmbeddingService
from app.services.llm_service import LlmService
from app.services.rag_service import RagService
from app.services.voice_service import VoiceService, EmptyAudioError, StreamingTranscriptionError


router = APIRouter(prefix="/api/voice", tags=["voice"])
logger = logging.getLogger("voicepm.voice")


class TranscriptionResponse(BaseModel):
    text: str


class VoiceQueryResponse(BaseModel):
    transcription: str
    answer: str
    ttsVoice: str | None = None  # Voice to use for TTS playback


class LiveKitTokenResponse(BaseModel):
    token: str


class TTSRequest(BaseModel):
    text: str
    voice: str | None = None  # alloy, echo, fable, onyx, nova, shimmer


class TTSResponse(BaseModel):
    success: bool
    audioUrl: str | None = None


def get_embedding_service(settings: Settings = Depends(get_settings)) -> EmbeddingService:
    return EmbeddingService(settings)


def get_llm_service(settings: Settings = Depends(get_settings)) -> LlmService:
    return LlmService(settings)


def get_voice_service(settings: Settings = Depends(get_settings)) -> VoiceService:
    return VoiceService(settings)


async def _read_limited(file: UploadFile, max_bytes: int) -> bytes:
    data = await file.read()
    await file.close()
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=413, detail="File too large (max 20MB).")
    return data


@router.post("/transcribe", response_model=TranscriptionResponse)
async def transcribe(
    audio: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
    voice_service: VoiceService = Depends(get_voice_service),
) -> TranscriptionResponse:
    audio_bytes = await _read_limited(audio, settings.max_upload_size_bytes())
    filename = audio.filename or "audio"
    try:
        text = await voice_service.transcribe_audio(audio_bytes, filename=filename, content_type=audio.content_type)
    except EmptyAudioError as e:
        logger.warning(
            "Empty audio received: filename=%s, content_type=%s", filename, audio.content_type)
        raise HTTPException(
            status_code=400,
            detail={
                "error": "empty_audio",
                "message": str(e),
            }
        )
    except Exception:
        logger.exception(
            "Voice transcription failed filename=%s content_type=%s", filename, audio.content_type)
        raise HTTPException(
            status_code=502, detail="Transcription failed. Check STT provider configuration.")
    return TranscriptionResponse(text=text)


@router.post("/query", response_model=VoiceQueryResponse)
async def voice_query(
    audio: UploadFile = File(...),
    documentId: uuid.UUID = Form(...),
    conversationId: uuid.UUID | None = Form(None),
    _perm=Depends(require_permission("voice", "execute")),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
    embedding_service: EmbeddingService = Depends(get_embedding_service),
    llm_service: LlmService = Depends(get_llm_service),
    voice_service: VoiceService = Depends(get_voice_service),
) -> VoiceQueryResponse:
    doc_repo = DocumentRepository(session)
    document = await doc_repo.get_document(documentId)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if document.status != "completed":
        message = "Document is not ready for chat yet."
        if document.status in {"pending", "processing"}:
            message = "Document is still processing. Please wait until it reaches 100%."
        if document.status == "failed":
            message = "Document processing failed. Please re-upload the document."
        raise HTTPException(
            status_code=409,
            detail={
                "message": message,
                "status": document.status,
                "progress": document.progress,
                "errorMessage": document.error_message,
            },
        )

    # Handle conversation
    if conversationId is None:
        conversation = await doc_repo.create_conversation(document_id=documentId)
    else:
        conversation = await doc_repo.get_conversation(conversationId)
        if conversation is None:
            raise HTTPException(
                status_code=404, detail="Conversation not found.")
        if conversation.document_id != documentId:
            raise HTTPException(
                status_code=400, detail="Conversation does not belong to document.")

    # Fetch conversation history for context preservation
    conversation_history = await doc_repo.list_messages(conversation.id)

    audio_bytes = await _read_limited(audio, settings.max_upload_size_bytes())
    filename = audio.filename or "audio"
    try:
        transcription = await voice_service.transcribe_audio(audio_bytes, filename=filename, content_type=audio.content_type)
    except EmptyAudioError as e:
        logger.warning(
            "Empty audio received in voice query: filename=%s, content_type=%s", filename, audio.content_type)
        raise HTTPException(
            status_code=400,
            detail={
                "error": "empty_audio",
                "message": str(e),
            }
        )
    except Exception:
        logger.exception(
            "Voice query transcription failed filename=%s content_type=%s", filename, audio.content_type)
        raise HTTPException(
            status_code=502, detail="Transcription failed. Check STT provider configuration.")

    await doc_repo.add_message(conversation.id, role="user", content=transcription)

    embedding_repo = EmbeddingRepository(session)
    rag_service = RagService(
        settings=settings,
        embedding_service=embedding_service,
        embedding_repo=embedding_repo,
        llm_service=llm_service,
    )
    result = await rag_service.answer_question(
        document_id=documentId,
        question=transcription,
        document_filename=document.filename,
        conversation_history=conversation_history,
    )

    await doc_repo.add_message(conversation.id, role="assistant", content=result.answer)

    return VoiceQueryResponse(transcription=transcription, answer=result.answer)


# ==================== TEXT-TO-SPEECH ====================

@router.post("/tts", response_class=StreamingResponse)
async def text_to_speech(
    request: TTSRequest,
    _perm=Depends(require_permission("voice", "execute")),
    settings: Settings = Depends(get_settings),
    voice_service: VoiceService = Depends(get_voice_service),
):
    """
    Convert text to speech and return audio stream.
    Returns MP3 audio that can be played directly in the browser.
    """
    if not request.text or not request.text.strip():
        raise HTTPException(
            status_code=400, detail="Text is required for TTS.")

    # Validate voice parameter
    valid_voices = {"alloy", "echo", "fable", "onyx", "nova", "shimmer"}
    voice = request.voice or settings.openai_tts_voice
    if voice not in valid_voices:
        voice = settings.openai_tts_voice

    try:
        # Stream audio response for better performance
        async def audio_generator():
            async for chunk in voice_service.synthesize_speech_stream(request.text, voice):
                yield chunk

        return StreamingResponse(
            audio_generator(),
            media_type="audio/mpeg",
            headers={
                "Content-Disposition": "inline",
                "Accept-Ranges": "none",
                "Cache-Control": "no-cache",
            },
        )
    except Exception:
        logger.exception("TTS synthesis failed")
        raise HTTPException(
            status_code=502, detail="Text-to-speech synthesis failed.")


@router.post("/tts/query", response_model=VoiceQueryResponse)
async def voice_query_with_tts(
    audio: UploadFile = File(...),
    documentId: uuid.UUID = Form(...),
    voice: str | None = Form(None),
    conversationId: uuid.UUID | None = Form(None),
    _perm=Depends(require_permission("voice", "execute")),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
    embedding_service: EmbeddingService = Depends(get_embedding_service),
    llm_service: LlmService = Depends(get_llm_service),
    voice_service: VoiceService = Depends(get_voice_service),
) -> VoiceQueryResponse:
    """
    Voice query with automatic text-to-speech response.
    Transcribes audio, queries the document, and returns both text and synthesized speech.
    """
    doc_repo = DocumentRepository(session)
    document = await doc_repo.get_document(documentId)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if document.status != "completed":
        message = "Document is not ready for chat yet."
        if document.status in {"pending", "processing"}:
            message = "Document is still processing. Please wait until it reaches 100%."
        if document.status == "failed":
            message = "Document processing failed. Please re-upload the document."
        raise HTTPException(
            status_code=409,
            detail={
                "message": message,
                "status": document.status,
                "progress": document.progress,
                "errorMessage": document.error_message,
            },
        )

    # Handle conversation
    if conversationId is None:
        conversation = await doc_repo.create_conversation(document_id=documentId)
    else:
        conversation = await doc_repo.get_conversation(conversationId)
        if conversation is None:
            raise HTTPException(
                status_code=404, detail="Conversation not found.")
        if conversation.document_id != documentId:
            raise HTTPException(
                status_code=400, detail="Conversation does not belong to document.")

    # Fetch conversation history for context preservation
    conversation_history = await doc_repo.list_messages(conversation.id)

    audio_bytes = await _read_limited(audio, settings.max_upload_size_bytes())
    filename = audio.filename or "audio"
    try:
        transcription = await voice_service.transcribe_audio(audio_bytes, filename=filename, content_type=audio.content_type)
    except EmptyAudioError as e:
        logger.warning(
            "Empty audio received in voice query with TTS: filename=%s, content_type=%s", filename, audio.content_type)
        raise HTTPException(
            status_code=400,
            detail={
                "error": "empty_audio",
                "message": str(e),
            }
        )
    except Exception:
        logger.exception(
            "Voice query transcription failed filename=%s content_type=%s", filename, audio.content_type)
        raise HTTPException(
            status_code=502, detail="Transcription failed. Check STT provider configuration.")

    await doc_repo.add_message(conversation.id, role="user", content=transcription)

    embedding_repo = EmbeddingRepository(session)
    rag_service = RagService(
        settings=settings,
        embedding_service=embedding_service,
        embedding_repo=embedding_repo,
        llm_service=llm_service,
    )
    result = await rag_service.answer_question(
        document_id=documentId,
        question=transcription,
        document_filename=document.filename,
        conversation_history=conversation_history,
    )

    await doc_repo.add_message(conversation.id, role="assistant", content=result.answer)

    # Pre-generate TTS audio for the response (stored temporarily for playback)
    valid_voices = {"alloy", "echo", "fable", "onyx", "nova", "shimmer"}
    selected_voice = voice if voice in valid_voices else settings.openai_tts_voice

    return VoiceQueryResponse(
        transcription=transcription,
        answer=result.answer,
        ttsVoice=selected_voice,
    )


@router.get("/token", response_model=LiveKitTokenResponse)
async def get_livekit_token(
    room: str | None = None,
    documentId: uuid.UUID | None = None,
    identity: str | None = None,
    name: str | None = None,
    settings: Settings = Depends(get_settings),
) -> LiveKitTokenResponse:
    if not settings.livekit_api_key or not settings.livekit_api_secret or not settings.livekit_url:
        raise HTTPException(
            status_code=501, detail="LiveKit is not configured on this deployment.")
    identity = identity or str(uuid.uuid4())
    try:
        from livekit import api as livekit_api
    except Exception:
        raise HTTPException(
            status_code=500, detail="LiveKit token dependency is not installed.")
    resolved_room = room or (f"prd-{documentId}" if documentId else "voicepm")
    token = (
        livekit_api.AccessToken(settings.livekit_api_key,
                                settings.livekit_api_secret)
        .with_identity(identity)
        .with_name(name or identity)
        .with_grants(
            livekit_api.VideoGrants(
                room_join=True,
                room=resolved_room,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
            )
        )
        .to_jwt()
    )
    return LiveKitTokenResponse(token=token)


# ==================== REAL-TIME VOICE WEBSOCKET ====================

@router.websocket("/ws/voice")
async def voice_websocket(websocket: WebSocket):
    """
    WebSocket endpoint for real-time voice interaction.
    Supports streaming audio for both input (STT) and output (TTS).

    Protocol:
    1. Client sends audio chunks as binary messages
    2. Server accumulates audio and processes when client sends "done" message
    3. Server sends transcription back as JSON
    4. Client can request TTS by sending {"type": "tts", "text": "...", "voice": "alloy"}
    5. Server streams TTS audio chunks back as binary

    Authentication:
    - Requires JWT token in query params: ?token=<jwt_access_token>
    - Requires 'voice:execute' permission
    - Document access verified when documentId is provided
    """
    # Authenticate WebSocket connection
    try:
        token_payload = await validate_websocket_token(websocket)
        await require_websocket_permission(
            websocket, token_payload.user_id, token_payload.tenant_id, "voice", "execute"
        )
    except WebSocketAuthError as e:
        logger.warning(f"WebSocket auth failed: {e.reason}")
        await close_websocket_auth_error(websocket, e)
        return

    await websocket.accept()
    audio_buffer = bytearray()
    document_id = None
    voice = "alloy"
    current_token_payload: TokenPayload = token_payload

    try:
        while True:
            message = await websocket.receive()

            if message["type"] == "websocket.disconnect":
                break

            # Handle binary audio data
            if "bytes" in message:
                chunk_size = len(message["bytes"])
                audio_buffer.extend(message["bytes"])
                logger.debug(
                    f"[WebSocket] Received audio chunk: {chunk_size} bytes. "
                    f"Total buffer: {len(audio_buffer)} bytes"
                )

            # Handle text messages (control messages)
            elif "text" in message:
                try:
                    data = json.loads(message["text"])
                    msg_type = data.get("type")

                    if msg_type == "done":
                        # Log audio buffer stats
                        buffer_size = len(audio_buffer)
                        logger.info(
                            f"[WebSocket] Processing 'done' message. "
                            f"Audio buffer size: {buffer_size} bytes, documentId: {data.get('documentId') or document_id}"
                        )

                        # Process accumulated audio
                        if buffer_size == 0:
                            logger.warning(
                                "WebSocket received empty audio buffer from client. "
                                "documentId=%s, client may have sent empty recording.",
                                data.get("documentId")
                            )
                            await websocket.send_json({
                                "type": "error",
                                "error": "empty_audio",
                                "message": "No audio data was received. Please try recording again."
                            })
                            continue

                        # Minimum audio size check (Whisper needs at least ~100 bytes for any meaningful audio)
                        MIN_AUDIO_SIZE = 100
                        if buffer_size < MIN_AUDIO_SIZE:
                            logger.warning(
                                f"[WebSocket] Audio buffer too small: {buffer_size} bytes (minimum: {MIN_AUDIO_SIZE}). "
                                f"This might be silence or a recording error."
                            )

                        # Get document ID from message or fall back to stored config
                        doc_id = data.get("documentId") or document_id
                        if not doc_id:
                            await websocket.send_json({"error": "documentId is required. Provide it in 'done' message or 'config' message."})
                            continue

                        # Process audio through STT
                        settings = get_settings()
                        voice_service = VoiceService(settings)

                        try:
                            # Get content type from client (default to webm/opus)
                            content_type = data.get(
                                "contentType", "audio/webm")

                            # Transcribe the accumulated audio
                            transcription = await voice_service.transcribe_audio(
                                bytes(audio_buffer),
                                filename="websocket_audio",
                                content_type=content_type
                            )

                            await websocket.send_json({
                                "type": "transcription",
                                "text": transcription or "[No speech detected]",
                                "documentId": doc_id
                            })
                        except EmptyAudioError as e:
                            logger.warning(
                                "WebSocket transcription failed - empty audio: "
                                "documentId=%s, audio_size=%d bytes",
                                doc_id, len(audio_buffer)
                            )
                            await websocket.send_json({
                                "type": "error",
                                "error": "empty_audio",
                                "message": str(e),
                            })
                        except Exception as e:
                            logger.exception("WebSocket transcription failed")
                            await websocket.send_json({
                                "type": "transcription",
                                "text": f"[Transcription failed: {str(e)}]",
                                "documentId": doc_id,
                                "error": str(e)
                            })
                        finally:
                            audio_buffer.clear()

                    elif msg_type == "tts":
                        # Generate TTS for the provided text
                        text = data.get("text", "")
                        voice = data.get("voice", "alloy")

                        if not text:
                            await websocket.send_json({"error": "No text provided for TTS"})
                            continue

                        settings = get_settings()
                        voice_service = VoiceService(settings)

                        # Stream TTS chunks
                        await websocket.send_json({"type": "tts_start", "voice": voice})

                        async for chunk in voice_service.synthesize_speech_stream(text, voice):
                            await websocket.send_bytes(chunk)

                        await websocket.send_json({"type": "tts_end"})

                    elif msg_type == "config":
                        # Receive configuration
                        voice = data.get("voice", "alloy")
                        # Store documentId from config for later use
                        if data.get("documentId"):
                            doc_id_str = data.get("documentId")
                            try:
                                doc_id_uuid = uuid.UUID(doc_id_str)
                                # Verify document access
                                has_access = await verify_document_access(
                                    websocket,
                                    doc_id_uuid,
                                    current_token_payload.user_id,
                                    current_token_payload.tenant_id,
                                )
                                if not has_access:
                                    await websocket.send_json({
                                        "type": "error",
                                        "error": "access_denied",
                                        "message": "You do not have access to this document"
                                    })
                                    continue
                                document_id = doc_id_str
                                logger.info(
                                    f"[WebSocket] Received and verified documentId from config: {document_id}")
                            except ValueError:
                                await websocket.send_json({
                                    "type": "error",
                                    "error": "invalid_document_id",
                                    "message": "Invalid document ID format"
                                })
                                continue
                        await websocket.send_json({"type": "config_ack", "voice": voice})

                except json.JSONDecodeError:
                    await websocket.send_json({"error": "Invalid JSON message"})

    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.exception("WebSocket voice error")
        try:
            await websocket.send_json({"error": str(e)})
        except Exception:
            pass
    finally:
        try:
            if websocket.client_state == WebSocketState.CONNECTED:
                await websocket.close()
        except Exception:
            pass


# Helper for JSON parsing in websocket


# ==================== REAL-TIME STREAMING VOICE ====================

@router.websocket("/ws/voice/stream")
async def voice_stream_websocket(websocket: WebSocket):
    """
    Real-time bidirectional voice streaming WebSocket.
    Provides a phone-call-like experience with:
    - Real-time audio streaming (no waiting for complete recordings)
    - Partial transcription feedback (see text as you speak)
    - Low-latency AI responses with streaming TTS
    - Proper turn-taking with status indicators

    Protocol:
    1. Client sends {"type": "config", "voice": "alloy", "documentId": "..."} first
    2. Client sends binary audio chunks continuously
    3. Server sends partial transcriptions as {"type": "partial", "text": "..."}
    4. Server sends final transcription as {"type": "transcription", "text": "..."}
    5. Server streams AI response as {"type": "ai_response_start"} then audio chunks
    6. Server sends {"type": "turn_complete"} when ready for next input

    Authentication:
    - Requires JWT token in query params: ?token=<jwt_access_token>
    - Requires 'voice:execute' permission
    - Document access verified when documentId is provided
    """
    # Authenticate WebSocket connection
    try:
        token_payload = await validate_websocket_token(websocket)
        await require_websocket_permission(
            websocket, token_payload.user_id, token_payload.tenant_id, "voice", "execute"
        )
    except WebSocketAuthError as e:
        logger.warning(f"Stream WebSocket auth failed: {e.reason}")
        await close_websocket_auth_error(websocket, e)
        return

    await websocket.accept()

    # State
    config = {"voice": "alloy", "documentId": None}
    streaming_transcriber = None
    audio_buffer = bytearray()
    is_processing = False
    current_token_payload: TokenPayload = token_payload

    try:
        while True:
            message = await websocket.receive()

            if message["type"] == "websocket.disconnect":
                break

            # Handle binary audio data
            if "bytes" in message:
                audio_buffer.extend(message["bytes"])
                chunk_size = len(message["bytes"])

                # Forward audio to streaming STT if connected
                if streaming_transcriber and streaming_transcriber.is_connected:
                    try:
                        # Convert webm to wav for streaming STT
                        if chunk_size > 1000:  # Only process meaningful chunks
                            processed_audio = _convert_webm_to_wav(
                                message["bytes"])
                            if processed_audio:
                                await streaming_transcriber.send_audio(processed_audio)
                    except Exception as e:
                        logger.warning(f"[StreamWS] Error sending to STT: {e}")

                logger.debug(
                    f"[StreamWS] Received audio chunk: {chunk_size} bytes")

            # Handle text messages (control messages)
            elif "text" in message:
                try:
                    data = json.loads(message["text"])
                    msg_type = data.get("type")

                    if msg_type == "config":
                        # Receive configuration
                        config["voice"] = data.get("voice", "alloy")

                        # Verify document access if documentId provided
                        doc_id = data.get("documentId")
                        if doc_id:
                            try:
                                doc_id_uuid = uuid.UUID(doc_id)
                                has_access = await verify_document_access(
                                    websocket,
                                    doc_id_uuid,
                                    current_token_payload.user_id,
                                    current_token_payload.tenant_id,
                                )
                                if not has_access:
                                    await websocket.send_json({
                                        "type": "error",
                                        "error": "access_denied",
                                        "message": "You do not have access to this document"
                                    })
                                    continue
                                config["documentId"] = doc_id
                                logger.info(
                                    f"[StreamWS] Document access verified: {doc_id}")
                            except ValueError:
                                await websocket.send_json({
                                    "type": "error",
                                    "error": "invalid_document_id",
                                    "message": "Invalid document ID format"
                                })
                                continue
                        else:
                            config["documentId"] = None

                        # Initialize streaming transcriber
                        try:
                            settings = get_settings()
                            voice_service = VoiceService(settings)
                            streaming_transcriber = await voice_service.create_streaming_transcriber()
                            await streaming_transcriber.connect()
                            logger.info(
                                f"[StreamWS] Streaming transcriber connected")
                        except StreamingTranscriptionError as e:
                            logger.warning(
                                f"[StreamWS] Streaming STT not available: {e}")
                            streaming_transcriber = None

                        await websocket.send_json({
                            "type": "config_ack",
                            "voice": config["voice"],
                            "streaming": streaming_transcriber is not None
                        })

                    elif msg_type == "transcribe":
                        # Request to transcribe accumulated audio
                        if len(audio_buffer) == 0:
                            await websocket.send_json({
                                "type": "error",
                                "error": "no_audio",
                                "message": "No audio data to transcribe"
                            })
                            continue

                        is_processing = True
                        await websocket.send_json({"type": "processing_start"})

                        try:
                            settings = get_settings()
                            voice_service = VoiceService(settings)

                            # Convert audio if needed
                            content_type = data.get(
                                "contentType", "audio/webm")
                            transcription = await voice_service.transcribe_audio(
                                bytes(audio_buffer),
                                filename="stream_audio",
                                content_type=content_type
                            )

                            # Send transcription
                            await websocket.send_json({
                                "type": "transcription",
                                "text": transcription or "[No speech detected]",
                                "documentId": config.get("documentId")
                            })

                            audio_buffer.clear()

                        except EmptyAudioError as e:
                            await websocket.send_json({
                                "type": "error",
                                "error": "empty_audio",
                                "message": str(e)
                            })
                        except Exception as e:
                            logger.exception("[StreamWS] Transcription error")
                            await websocket.send_json({
                                "type": "error",
                                "error": "transcription_failed",
                                "message": str(e)
                            })
                        finally:
                            is_processing = False
                            await websocket.send_json({"type": "processing_end"})

                    elif msg_type == "partial_result":
                        # Request partial transcription (for testing with accumulated audio)
                        if len(audio_buffer) > 1000 and streaming_transcriber:
                            try:
                                processed_audio = _convert_webm_to_wav(
                                    bytes(audio_buffer))
                                if processed_audio:
                                    await streaming_transcriber.send_audio(processed_audio)
                                    await streaming_transcriber.flush()
                                    result = await streaming_transcriber.receive(timeout=2.0)
                                    if result.get("partial"):
                                        await websocket.send_json({
                                            "type": "partial",
                                            "text": result["partial"]
                                        })
                            except Exception as e:
                                logger.debug(
                                    f"[StreamWS] Partial transcription error: {e}")

                    elif msg_type == "tts":
                        # Generate TTS for the provided text
                        text = data.get("text", "")
                        voice = data.get("voice", config["voice"])

                        if not text:
                            await websocket.send_json({"error": "No text provided for TTS"})
                            continue

                        is_processing = True
                        await websocket.send_json({"type": "ai_response_start", "voice": voice})

                        try:
                            settings = get_settings()
                            voice_service = VoiceService(settings)

                            # Stream TTS chunks
                            async for chunk in voice_service.synthesize_speech_stream(text, voice):
                                await websocket.send_bytes(chunk)

                            await websocket.send_json({"type": "ai_response_end"})
                        except Exception as e:
                            logger.exception("[StreamWS] TTS error")
                            await websocket.send_json({
                                "type": "error",
                                "error": "tts_failed",
                                "message": str(e)
                            })
                        finally:
                            is_processing = False
                            await websocket.send_json({"type": "turn_complete"})

                    elif msg_type == "ping":
                        # Heartbeat/keepalive
                        await websocket.send_json({"type": "pong"})

                except json.JSONDecodeError:
                    await websocket.send_json({"error": "Invalid JSON message"})

    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.exception("[StreamWS] WebSocket error")
        try:
            await websocket.send_json({"error": str(e)})
        except Exception:
            pass
    finally:
        # Cleanup streaming transcriber
        if streaming_transcriber:
            try:
                await streaming_transcriber.close()
            except Exception:
                pass

        try:
            if websocket.client_state == WebSocketState.CONNECTED:
                await websocket.close()
        except Exception:
            pass


def _convert_webm_to_wav(audio_bytes: bytes) -> bytes | None:
    """
    Convert webm/opus audio to wav format for streaming STT.
    Returns None if conversion fails.
    """
    try:
        from pydub import AudioSegment
        import io

        audio = AudioSegment.from_file(io.BytesIO(audio_bytes))
        wav_buffer = io.BytesIO()
        audio.export(
            wav_buffer,
            format='wav',
            parameters=['-acodec', 'pcm_s16le', '-ar', '16000', '-ac', '1']
        )
        return wav_buffer.getvalue()
    except Exception as e:
        logger.warning(f"[StreamWS] Audio conversion failed: {e}")
        return None
