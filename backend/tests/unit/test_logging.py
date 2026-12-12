from __future__ import annotations

import json

from app.observability.logging import bind_context, clear_context, configure_logging, get_logger, redact


def test_redact_masks_phone_and_email():
    out = redact("call (512) 555-0142 or +1 512-555-0199, mail jane.doe@example.com")
    assert "555-0142" not in out and "0142" in out
    assert "jane.doe" not in out and "example.com" in out


def test_json_log_line_has_context_and_is_redacted(capsys):
    configure_logging("INFO", json=True)
    clear_context()
    bind_context(trace_id="t1", tenant_id="ten_1")
    get_logger("test").info("caller.said", text="my number is 512-555-0142")
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["trace_id"] == "t1"
    assert line["tenant_id"] == "ten_1"
    assert "555-0142" not in line["text"]
    clear_context()
