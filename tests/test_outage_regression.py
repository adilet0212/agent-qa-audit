"""Regression test: a provider outage must not lose the email (SPEC decision 4, fixed in 7b9fc2d).

Before the fix, POST /emails answered a bare 500 and stored nothing. The fake model fails like a
provider 503 for any email tagged [fake-model: outage]; the service retries 3 times, then stores.
"""

import pytest

pytestmark = pytest.mark.fake

BODY = "Pick up 10 skids in Toronto ON on Dec 15, deliver to Buffalo NY on Dec 16."


def test_outage_stores_the_email_as_extraction_failed(post_email, api, new_message_id):
    email = {
        "messageId": new_message_id("outage"),
        "subject": "Load tender [fake-model: outage]",
        "body": BODY,
        "receivedAt": "2026-12-14T09:00:00-05:00",
    }

    result = post_email(email)

    assert result.status_code == 201, result.body
    assert result.body["status"] == "extraction_failed"
    assert any("provider" in reason.lower() for reason in result.body["reviewReasons"])
    stored = api.get(f"/orders/{result.body['id']}")
    assert stored.status_code == 200
    assert stored.body["emailBody"] == BODY


def test_resend_after_outage_reextracts_in_place(post_email, new_message_id):
    message_id = new_message_id("outage-resend")
    failed = post_email(
        {
            "messageId": message_id,
            "subject": "Load tender [fake-model: outage]",
            "body": BODY,
            "receivedAt": "2026-12-14T09:00:00-05:00",
        }
    )
    # Same Message-ID, so it's the same email; this time the (fake) provider answers.
    resent = post_email(
        {
            "messageId": message_id,
            "subject": "Load tender",
            "body": BODY,
            "receivedAt": "2026-12-14T09:00:00-05:00",
        }
    )

    assert failed.body["status"] == "extraction_failed"
    assert resent.status_code == 200
    assert resent.body["id"] == failed.body["id"]
    assert resent.body["status"] != "extraction_failed"
