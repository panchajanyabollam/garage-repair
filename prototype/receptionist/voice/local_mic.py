"""Talk to the receptionist through your laptop's mic and speakers (no phone needed)."""

from __future__ import annotations

from loguru import logger

from ..agent.session import prepare_call
from ..config import get_settings
from .pipeline import run_call


async def run_local(tenant_id: str, caller_number: str = "+15555550123"):
    from pipecat.transports.local.audio import LocalAudioTransport, LocalAudioTransportParams

    s = get_settings()
    transport = LocalAudioTransport(LocalAudioTransportParams(audio_in_enabled=True, audio_out_enabled=True))
    call = await prepare_call(tenant_id, "voice", caller_number=caller_number)

    async def on_transfer(number: str):
        logger.warning(f"[transfer] a phone call would now be connected to {number}")

    await run_call(transport, call, s, on_transfer=on_transfer, connect_events=False)
