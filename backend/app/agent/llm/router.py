"""LLM router (BUILD_SPEC 8.5): primary model with a first-token deadline, one retry on the fallback.

- The primary must start producing content within `first_token_timeout_s` (default 1.5 s) or fail with a
  retryable error; then the same request goes once to the fallback provider.
- If the primary fails after text was already streamed to the caller, there is no silent retry (the caller
  heard part of an answer): the router raises `LLMUnavailable` and the agent recovers with a fixed line.
- If both fail: `LLMUnavailable`.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

from app.agent.llm.types import (
    Completion,
    FirstToken,
    LLMClient,
    LLMError,
    LLMEvent,
    LLMUnavailable,
    Msg,
    TextDelta,
    ToolSpec,
)
from app.observability.logging import get_logger

log = get_logger(__name__)


class LLMRouter:
    def __init__(
        self, primary: LLMClient, fallback: LLMClient | None = None, first_token_timeout_s: float = 1.5
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.first_token_timeout_s = first_token_timeout_s

    @property
    def model(self) -> str:
        return self.primary.model

    async def _guarded(
        self, client: LLMClient, system: str, messages: list[Msg], tools: list[ToolSpec], max_tokens: int
    ) -> AsyncIterator[LLMEvent]:
        it = client.stream(system=system, messages=messages, tools=tools, max_tokens=max_tokens).__aiter__()
        started = False
        try:
            while True:
                try:
                    if started:
                        ev = await it.__anext__()
                    else:
                        ev = await asyncio.wait_for(it.__anext__(), self.first_token_timeout_s)
                except StopAsyncIteration:
                    return
                except TimeoutError as exc:
                    raise LLMError(f"{client.name}: no first token in {self.first_token_timeout_s}s") from exc
                if isinstance(ev, FirstToken | TextDelta | Completion):
                    started = True
                yield ev
        finally:
            with contextlib.suppress(Exception):
                await it.aclose()  # type: ignore[attr-defined]

    async def stream(
        self, *, system: str, messages: list[Msg], tools: list[ToolSpec], max_tokens: int
    ) -> AsyncIterator[LLMEvent]:
        emitted_text = False
        try:
            async for ev in self._guarded(self.primary, system, messages, tools, max_tokens):
                if isinstance(ev, TextDelta):
                    emitted_text = True
                yield ev
            return
        except LLMError as exc:
            log.warning("llm.primary_failed", provider=self.primary.name, error=str(exc))
            if emitted_text or self.fallback is None:
                raise LLMUnavailable(str(exc)) from exc
        try:
            async for ev in self._guarded(self.fallback, system, messages, tools, max_tokens):
                if isinstance(ev, Completion):
                    ev.usage.fallback_used = True
                yield ev
        except LLMError as exc:
            log.error("llm.fallback_failed", provider=self.fallback.name, error=str(exc))
            raise LLMUnavailable(str(exc)) from exc
