"""Caller language detection (BUILD_SPEC 8.4): English/Spanish from the caller's own words.

Cheap and deterministic so it can run before every turn; the model also sees the conversation and answers
in the caller's language. A switch needs a clear signal (an explicit request or several Spanish markers).
"""

from __future__ import annotations

import re

_ES_MARKERS = {
    "hola", "gracias", "puerta", "garaje", "por", "favor", "quiero", "necesito", "tengo", "mi", "es",
    "está", "esta", "no", "el", "la", "los", "las", "una", "un", "que", "de", "con", "para", "se",
    "habla", "español", "me", "llamo", "soy", "vivo", "mañana", "tarde", "sí", "ayuda", "pueden",
    "puedo", "hablar", "primer", "horario", "bien", "motor", "resorte", "carro", "perdón", "usted",
}  # fmt: skip
_EN_MARKERS = {
    "hi", "hello", "thanks", "thank", "door", "garage", "my", "is", "the", "a", "and", "please", "need",
    "want", "can", "you", "it", "name", "i", "im", "of", "to", "for", "with", "this", "that",
    "yes", "works", "morning", "afternoon",
}  # fmt: skip
_SWITCH_ES = re.compile(r"\b(en )?español\b|\bspanish\b|habla(r)? español", re.IGNORECASE)
_SWITCH_EN = re.compile(r"\b(in )?english\b|\binglés\b", re.IGNORECASE)


def detect_language(text: str, current: str | None, allowed: list[str]) -> str:
    def pick(lang: str) -> str:
        return lang if lang in allowed else (current or allowed[0])

    if _SWITCH_ES.search(text) and "english" not in text.lower():
        return pick("es")
    if _SWITCH_EN.search(text):
        return pick("en")
    words = re.findall(r"[a-záéíóúñü¿¡]+", text.lower())
    es = sum(w in _ES_MARKERS for w in words) + 2 * len(re.findall(r"[ñ¿¡áéíóú]", text.lower()))
    en = sum(w in _EN_MARKERS for w in words)
    if es >= 3 and es > en * 1.5:
        return pick("es")
    if en >= 3 and en > es * 1.5:
        return pick("en")
    return current or pick("en")
