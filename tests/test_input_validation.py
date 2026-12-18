"""Requests the API must refuse before any model call: 400 and nothing stored.

The body limits come from inboundEmailSchema (src/orders/order.schema.ts:138): 1-20,000 chars.
"""

import pytest

from audit.emails import load_raw


def _stored_message_ids(api) -> set[str]:
    return {order["messageId"] for order in api.get("/orders").body}


# Both run in either mode: a refused request never reaches the model.
@pytest.mark.parametrize("name", ["very_long_01", "empty_body_01"])
def test_out_of_bounds_body_is_refused_and_not_stored(name, post_email, api, new_message_id):
    email = load_raw(name) | {"messageId": new_message_id(name)}

    result = post_email(email)

    assert result.status_code == 400, result.body
    assert email["messageId"] not in _stored_message_ids(api)


# The exact boundary. 20,000 characters reaches the model, so this one is fake-only.
@pytest.mark.fake
@pytest.mark.parametrize(("length", "status"), [(20_000, 201), (20_001, 400)])
def test_body_length_boundary(length, status, post_email, new_message_id):
    email = {
        "messageId": new_message_id("boundary"),
        "subject": "Boundary check",
        "body": "x" * length,
        "receivedAt": "2026-12-14T09:00:00-05:00",
    }

    assert post_email(email).status_code == status
