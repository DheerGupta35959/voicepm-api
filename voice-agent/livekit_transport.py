from __future__ import annotations

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.runner.livekit import generate_token_with_agent
from pipecat.transports.livekit.transport import LiveKitParams, LiveKitTransport

from config import VoiceAgentSettings


def create_livekit_transport(settings: VoiceAgentSettings) -> LiveKitTransport:
    token = generate_token_with_agent(
        settings.livekit_room_name,
        settings.livekit_bot_name,
        settings.livekit_api_key,
        settings.livekit_api_secret,
    )

    params = LiveKitParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        vad_enabled=True,
        vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2)),
    )

    return LiveKitTransport(
        url=settings.livekit_url,
        token=token,
        room_name=settings.livekit_room_name,
        params=params,
    )
