"""Triage keyword net (BUILD_SPEC 8.3 step 1). Trade-neutral: keywords come from the vertical pack.

A keyword matches when its words appear in order with at most `MAX_GAP` other words between them, so
"spring broke" also catches "spring just broke" and "carro atrapado" catches "carro está atrapado".
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

LEVELS = ("routine", "urgent", "safety")  # least to most severe
MAX_GAP = 1


def severity(level: str) -> int:
    return LEVELS.index(level) if level in LEVELS else 0


def stricter(a: str, b: str) -> str:
    return a if severity(a) >= severity(b) else b


def _words(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c)).replace("'", "").replace("\u2019", "")
    return re.findall(r"[a-z0-9]+", folded)


def _matches(words: Sequence[str], phrase: Sequence[str]) -> bool:
    if not phrase:
        return False
    for start, w in enumerate(words):
        if w != phrase[0]:
            continue
        pos, ok = start, True
        for p in phrase[1:]:
            window = words[pos + 1 : pos + 2 + MAX_GAP]
            if p not in window:
                ok = False
                break
            pos = pos + 1 + window.index(p)
        if ok:
            return True
    return False


def keyword_triage(text: str, rules: Iterable[Mapping[str, Any]]) -> tuple[str, str, str | None]:
    """(level, reason, matched keyword) for the most severe rule whose keywords match `text`, any language."""
    words = _words(text)
    best: tuple[str, str, str | None] = ("routine", "", None)
    for rule in rules:
        level = str(rule["level"])
        if severity(level) <= severity(best[0]):
            continue
        for kws in dict(rule.get("keywords") or {}).values():
            hit = next((k for k in kws if _matches(words, _words(k))), None)
            if hit:
                best = (level, str(rule.get("reason", "")), hit)
                break
    return best
