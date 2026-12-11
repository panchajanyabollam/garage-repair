"""Voice pipeline (Pipecat).

    caller audio -> VAD -> Whisper STT -> triage hint -> LLM (+tools) -> TTS -> caller audio

The pipeline is built from Settings only, so the laptop (CPU, Ollama, Whisper
"small") and the GPU box (CUDA, vLLM, Whisper large-v3-turbo) run the same code.
The transport is passed in: Twilio media stream for phone calls, or local
mic/speakers for testing on a laptop.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from loguru import logger
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    EndWorkerFrame,
    Frame,
    FunctionCallResultProperties,
    TranscriptionFrame,
    TTSSpeakFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.whisper.stt import WhisperSTTService

from ..agent.prompt import triage_hint
from ..agent.session import PreparedCall
from ..config import Settings
from ..packs import VerticalPack

TransferFn = Callable[[str], Awaitable[None]]


class TriageHint(FrameProcessor):
    """Appends the pack's keyword-triage hint to what the caller said."""

    def __init__(self, pack: VerticalPack):
        super().__init__()
        self.pack = pack

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, TranscriptionFrame):
            hit = self.pack.triage_text(frame.text)
            if hit and hit[0] != "routine":
                frame.text = f"{frame.text}\n{triage_hint(*hit)}"
        await self.push_frame(frame, direction)


def make_stt(s: Settings):
    # language=None lets Whisper detect English vs Spanish on every utterance.
    return WhisperSTTService(device=s.stt_device, compute_type=s.stt_compute_type,
                             settings=WhisperSTTService.Settings(model=s.stt_model, language=None))


def make_tts(s: Settings):
    if s.tts_engine == "piper":
        from pipecat.services.piper.tts import PiperTTSService
        return PiperTTSService(use_cuda=s.stt_device == "cuda",
                               settings=PiperTTSService.Settings(voice=s.tts_voice))
    from pipecat.services.kokoro.tts import KokoroTTSService
    return KokoroTTSService(settings=KokoroTTSService.Settings(voice=s.tts_voice))


def make_llm(s: Settings):
    extra = {"extra_body": s.llm_extra_body} if s.llm_extra_body else {}
    return OpenAILLMService(api_key=s.llm_api_key, base_url=s.llm_base_url,
                            settings=OpenAILLMService.Settings(model=s.llm_model,
                                                               temperature=s.llm_temperature,
                                                               extra=extra))


def _tools_schema(specs: list[dict]) -> ToolsSchema:
    return ToolsSchema(standard_tools=[
        FunctionSchema(name=f["function"]["name"], description=f["function"]["description"],
                       properties=f["function"]["parameters"]["properties"],
                       required=f["function"]["parameters"]["required"])
        for f in specs
    ])


def _transcript(context: LLMContext) -> list[dict]:
    out = []
    for m in context.get_messages():
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            text = m["content"].split("\n[triage hint")[0].strip()
            if text:
                out.append({"role": m["role"], "text": text})
    return out


async def run_call(transport, call: PreparedCall, s: Settings, *, sample_rate: int | None = None,
                   on_transfer: TransferFn | None = None, connect_events: bool = True):
    """Run one call to completion, then write it to the call log."""
    llm = make_llm(s)
    context = LLMContext(
        messages=[{"role": "system", "content": call.system},
                  {"role": "assistant", "content": call.greeting}],
        tools=_tools_schema(call.tool_specs),
    )
    agg = LLMContextAggregatorPair(context, user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()))

    async def handle_tool(params: FunctionCallParams):
        name = params.function_name
        result = await call.tools.execute(name, dict(params.arguments))
        logger.info(f"tool {name} -> {result}")
        if name == "end_call":
            # The goodbye was spoken before the tool call; flush it, then hang up.
            await params.result_callback(result, properties=FunctionCallResultProperties(run_llm=False))
            await params.llm.push_frame(EndWorkerFrame(reason="end_call"))
            return
        await params.result_callback(result)  # LLM then says "connecting you now", etc.
        if name == "transfer_to_oncall" and "error" not in result and on_transfer:
            asyncio.create_task(on_transfer(call.state.transfer_to))

    llm.register_function(None, handle_tool)

    pipeline = Pipeline([
        transport.input(),
        make_stt(s),
        TriageHint(call.pack),
        agg.user(),
        llm,
        make_tts(s),
        transport.output(),
        agg.assistant(),
    ])
    params = PipelineParams(enable_metrics=True, enable_usage_metrics=True)
    if sample_rate:
        params.audio_in_sample_rate = params.audio_out_sample_rate = sample_rate
    worker = PipelineWorker(pipeline, params=params)

    if connect_events:  # network transports: greet when the caller is connected
        @transport.event_handler("on_client_connected")
        async def _connected(_t, _c):
            await worker.queue_frame(TTSSpeakFrame(call.greeting))

        @transport.event_handler("on_client_disconnected")
        async def _disconnected(_t, _c):
            await worker.cancel()
    else:  # local mic: speak right away
        await worker.queue_frame(TTSSpeakFrame(call.greeting))

    try:
        await PipelineRunner(handle_sigint=False).run(worker)
    finally:
        await call.finish(_transcript(context))
        logger.info(f"call {call.state.call_id} finished: triage={call.state.triage_level} "
                    f"transfer={call.state.transfer_to} summary={call.state.summary!r}")
