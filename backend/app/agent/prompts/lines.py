# ruff: noqa: E501
"""Fixed lines the agent says without the model (BUILD_SPEC 8.1, 8.3, 8.5, 8.6), English and Spanish.

These cover the moments that must never depend on a model: emergency handling, outages and guardrail
replacements. Trade-specific safety advice and forbidden advice come from the vertical pack.
"""

from __future__ import annotations

LINES: dict[str, dict[str, str]] = {
    "web_call_no_transfer": {
        "en": "This is a test call from the browser, so I can't put you through live. On a real phone call I would connect you now.",
        "es": "Esta es una llamada de prueba desde el navegador, así que no puedo transferirle en vivo. En una llamada real le comunicaría ahora.",
    },
    "transfer_announce": {
        "en": "This sounds like an emergency. I'm connecting you with our on-call technician right now. Please stay on the line.",
        "es": "Esto parece una emergencia. Le comunico ahora mismo con nuestro técnico de guardia. Por favor no cuelgue.",
    },
    "oncall_paged": {
        "en": "I've alerted our on-call technician, and they will call you back right away.",
        "es": "Ya avisé a nuestro técnico de guardia y le devolverá la llamada de inmediato.",
    },
    "transfer_failed": {
        "en": "I couldn't reach the technician directly, so I've marked this urgent and someone will call you back within minutes.",
        "es": "No pude comunicarme directamente con el técnico, así que lo marqué como urgente y alguien le llamará en unos minutos.",
    },
    "llm_down": {
        "en": "I'm sorry, I'm having trouble on my end. I've noted your number and someone will call you right back.",
        "es": "Lo siento, estoy teniendo problemas técnicos. Ya anoté su número y alguien le devolverá la llamada enseguida.",
    },
    "price_guard": {
        "en": "A technician confirms the exact price on site, and the office can tell you about the service call fee.",
        "es": "El técnico confirma el precio exacto en el lugar, y la oficina le puede informar sobre el cargo por la visita.",
    },
    "card_guard": {
        "en": "For your security I can't take card numbers over this line; the office will handle payment with you.",
        "es": "Por su seguridad no puedo tomar números de tarjeta por aquí; la oficina se encargará del pago con usted.",
    },
    "diy_guard": {
        "en": "For your safety, please don't try that repair yourself; our technician will take care of it.",
        "es": "Por su seguridad, no intente hacer esa reparación usted mismo; nuestro técnico se encargará.",
    },
    "too_many_steps": {
        "en": "Let me have someone from the office call you back to finish this.",
        "es": "Haré que alguien de la oficina le llame para terminar esto.",
    },
    "still_there": {
        "en": "Are you still there?",
        "es": "¿Sigue ahí?",
    },
    "transfer_next": {
        "en": "They didn't pick up. Let me try another technician for you now.",
        "es": "No contestaron. Déjeme intentar con otro técnico ahora mismo.",
    },
    "voice_fault": {
        "en": "I'm sorry, I'm having technical trouble. Someone from the office will call you right back at this number.",
        "es": "Lo siento, tengo problemas técnicos. Alguien de la oficina le devolverá la llamada a este número enseguida.",
    },
    "after_end": {
        "en": "Thanks for calling. Goodbye!",
        "es": "Gracias por llamar. ¡Hasta luego!",
    },
}


def line(key: str, lang: str) -> str:
    entry = LINES[key]
    return entry.get(lang) or entry["en"]
