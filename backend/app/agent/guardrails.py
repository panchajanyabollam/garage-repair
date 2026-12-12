"""Output guardrails (BUILD_SPEC 8.6), applied sentence by sentence before anything reaches the caller.

The model streams text; `SentenceGate` releases it one complete sentence at a time after checking it, so a
voice caller never hears a forbidden sentence and latency stays at one sentence. Checks:
- prices or dollar amounts when the tenant has not enabled price quoting,
- asking for payment card numbers,
- do-it-yourself advice the vertical pack forbids (pack regexes, so no trade logic here).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.agent.prompts.lines import line

_PRICE = re.compile(r"\$\s?\d|\b\d[\d,.]*\s?(dollars|dólares|dolares|usd|bucks)\b", re.IGNORECASE)
_CARD = re.compile(
    r"\b(card number|credit card|debit card|cvv|security code|número de (la )?tarjeta|tarjeta de crédito)\b",
    re.IGNORECASE,
)
_NEGATED = re.compile(r"\b(don'?t|do not|never|no|nunca|not)\b", re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclass
class Guardrails:
    lang: str = "en"
    quote_prices: bool = False
    forbidden_advice: list[re.Pattern[str]] = field(default_factory=list)
    hits: list[str] = field(default_factory=list)

    @classmethod
    def from_context(cls, ctx: dict[str, object], lang: str) -> Guardrails:
        patterns = ctx.get("forbidden_advice_patterns") or []
        assert isinstance(patterns, list)
        return cls(
            lang=lang,
            quote_prices=bool(ctx.get("quote_prices")),
            forbidden_advice=[re.compile(p, re.IGNORECASE) for p in patterns],
        )

    def check(self, sentence: str) -> str:
        """Return the sentence, or its safe replacement."""
        if not self.quote_prices and _PRICE.search(sentence):
            self.hits.append("price")
            return line("price_guard", self.lang)
        if _CARD.search(sentence) and not _NEGATED.search(sentence):
            self.hits.append("card")
            return line("card_guard", self.lang)
        if any(p.search(sentence) for p in self.forbidden_advice) and not _NEGATED.search(sentence):
            self.hits.append("diy")
            return line("diy_guard", self.lang)
        return sentence


@dataclass
class SentenceGate:
    guard: Guardrails
    _buf: str = ""
    _said: list[str] = field(default_factory=list)

    def feed(self, text: str) -> list[str]:
        """Add streamed text; return the complete, checked sentences ready to say."""
        self._buf += text
        parts = _SENTENCE_END.split(self._buf)
        if len(parts) == 1:
            return []
        self._buf = parts[-1]
        return self._release(parts[:-1])

    def flush(self) -> list[str]:
        rest, self._buf = self._buf, ""
        return self._release([rest])

    def _release(self, sentences: list[str]) -> list[str]:
        out = []
        for s in (s.strip() for s in sentences):
            if not s:
                continue
            checked = self.guard.check(s)
            if checked != s and checked in self._said:
                continue  # one replacement line is enough
            self._said.append(checked)
            out.append(checked)
        return out

    @property
    def said(self) -> str:
        return " ".join(self._said)
