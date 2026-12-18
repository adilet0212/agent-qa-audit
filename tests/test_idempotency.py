"""One email is one order, however often and however fast it arrives."""

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

pytestmark = pytest.mark.fake

EMAIL = {
    "subject": "Idempotency check",
    "body": "Pick up 10 skids in Toronto ON on Dec 15, deliver to Buffalo NY on Dec 16.",
    "receivedAt": "2026-12-14T09:00:00-05:00",
}


def test_same_message_id_twice_is_one_order(post_email_n_times, new_message_id):
    email = EMAIL | {"messageId": new_message_id("dup")}

    first, second = post_email_n_times(email, 2)

    assert (first.status_code, second.status_code) == (201, 200)
    assert second.body == first.body  # same order, unchanged


def test_same_content_without_message_id_is_one_order(post_email_n_times):
    # No messageId: the service keys on a hash of receivedAt + subject + body.
    email = EMAIL | {"subject": f"Idempotency check {uuid.uuid4()}"}

    first, second = post_email_n_times(email, 2)

    assert (first.status_code, second.status_code) == (201, 200)
    assert second.body["id"] == first.body["id"]


def test_five_simultaneous_copies_make_one_order(base_url, http, new_message_id):
    email = EMAIL | {"messageId": new_message_id("race")}

    def send(_):
        return http.post(f"{base_url}/emails", json=email, timeout=60)

    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(pool.map(send, range(5)))

    assert sorted(r.status_code for r in responses) == [200, 200, 200, 200, 201]
    assert len({r.json()["id"] for r in responses}) == 1
