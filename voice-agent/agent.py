from __future__ import annotations

import asyncio

from pipecat.frames.frames import TTSSpeakFrame
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask

from config import get_settings
from livekit_transport import create_livekit_transport
from pipeline import build_pipeline


async def main() -> None:
    settings = get_settings()

    transport = create_livekit_transport(settings)
    pipeline = build_pipeline(transport=transport, settings=settings)

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=16000,
            audio_out_sample_rate=24000,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        cancel_on_idle_timeout=False,
    )

    @transport.event_handler("on_first_participant_joined")
    async def on_first_participant_joined(transport, participant_id: str):
        await task.queue_frame(TTSSpeakFrame("Hi! Ask a question about the selected document."))

    runner = PipelineRunner()
    await runner.run(task)


if __name__ == "__main__":
    asyncio.run(main())
