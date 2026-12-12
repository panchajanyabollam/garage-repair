from __future__ import annotations

import pytest

from app.integrations.messaging.base import Email, MessagingError
from app.integrations.messaging.email_senders import SesEmail


class Stub:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self.fail = fail

    def send_email(self, **params):
        if self.fail:
            raise RuntimeError("MessageRejected: Email address is not verified")
        self.calls.append(params)
        return {"MessageId": "ses-1"}


async def test_ses_builds_simple_message_with_tags():
    stub = Stub()
    ses = SesEmail("DoorDesk <calls@doordesk.example>", "us-east-1", configuration_set="dd", client=stub)
    msg = Email(
        to="o@example.com",
        subject="Hi",
        text="t",
        html="<p>t</p>",
        reply_to="r@example.com",
        tag="welcome",
        metadata={"tenant_id": "a b:c"},
    )
    assert await ses.send(msg) == "ses-1"
    p = stub.calls[0]
    assert p["FromEmailAddress"] == "DoorDesk <calls@doordesk.example>"
    assert p["Destination"] == {"ToAddresses": ["o@example.com"]}
    assert p["Content"]["Simple"]["Body"]["Html"]["Data"] == "<p>t</p>"
    assert p["ReplyToAddresses"] == ["r@example.com"] and p["ConfigurationSetName"] == "dd"
    assert {"Name": "tenant_id", "Value": "a_b_c"} in p["EmailTags"]
    assert {"Name": "tag", "Value": "welcome"} in p["EmailTags"]


async def test_ses_errors_become_messaging_errors():
    with pytest.raises(MessagingError, match="not verified"):
        await SesEmail("x@example.com", "us-east-1", client=Stub(fail=True)).send(
            Email(to="o@example.com", subject="s", text="t")
        )
