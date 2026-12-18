"""Known bugs, written as tests of the RIGHT behaviour and marked xfail.

They fail today, which documents the bug. When a bug is fixed the test passes ("XPASS"):
remove the marker then. Repro steps and root causes: FINDINGS.md.
"""

import threading

import pytest

pytestmark = pytest.mark.fake

REVIEW = {
    "customerName": "Maple Ridge Foods",
    "referenceNumber": "9001",
    "equipmentType": "dry_van",
    "stops": [
        {"type": "pickup", "companyName": None, "street": None, "city": "Toronto", "region": "ON",
         "postalCode": None, "windowStart": "2026-12-15T08:00", "windowEnd": None},
        {"type": "delivery", "companyName": None, "street": None, "city": "Buffalo", "region": "NY",
         "postalCode": None, "windowStart": "2026-12-16T08:00", "windowEnd": None},
    ],
    "commodities": [
        {"description": None, "quantity": 10, "commodityType": "skid", "weightLbs": 12000}
    ],
    "rateAmount": None,
    "rateCurrency": None,
    "specialInstructions": None,
}  # fmt: skip


@pytest.fixture
def held_order_id(post_email, new_message_id):
    """A reviewable order: the fake provider fails, so it's stored as extraction_failed."""
    result = post_email(
        {
            "messageId": new_message_id("held"),
            "subject": "Load tender [fake-model: outage]",
            "body": "Pick up 10 skids in Toronto ON on Dec 15, deliver to Buffalo NY on Dec 16.",
            "receivedAt": "2026-12-14T09:00:00-05:00",
        }
    )
    assert result.body["status"] == "extraction_failed"
    return result.body["id"]


def _approve_twice_at_once(api, order_id) -> list[int]:
    start = threading.Barrier(2)  # release both requests at the same moment
    codes = []

    def approve():
        start.wait()
        codes.append(api.patch(f"/orders/{order_id}/review", REVIEW).status_code)

    threads = [threading.Thread(target=approve) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sorted(codes)


@pytest.mark.xfail(
    reason="Approve race: status is checked, then updated without a status condition "
    "(orders.service.ts:189-197, orders.repository.ts:167). Timing-dependent, so not strict.",
    strict=False,
)
def test_two_simultaneous_approvals_only_one_wins(api, post_email, new_message_id):
    # Five orders, two approvals each: every pair must end as one 200 and one 409.
    results = []
    for _ in range(5):
        order_id = post_email(
            {
                "messageId": new_message_id("race"),
                "subject": "Load tender [fake-model: outage]",
                "body": "Pick up 10 skids in Toronto ON on Dec 15, deliver to Buffalo NY.",
                "receivedAt": "2026-12-14T09:00:00-05:00",
            }
        ).body["id"]
        results.append(_approve_twice_at_once(api, order_id))

    doubles = sum(pair == [200, 200] for pair in results)
    assert results == [[200, 409]] * 5, f"both approvals won in {doubles} of 5 pairs: {results}"


@pytest.mark.xfail(
    reason="PATCH /orders/:id/review accepts any string as a date (order.schema.ts:115); "
    "Postgres rejects it at insert -> 500 instead of 400.",
    strict=True,
)
def test_review_with_a_non_date_window_is_a_400(api, held_order_id):
    body = REVIEW | {
        "stops": [REVIEW["stops"][0] | {"windowStart": "next Tuesday"}, REVIEW["stops"][1]]
    }

    assert api.patch(f"/orders/{held_order_id}/review", body).status_code == 400


def test_refused_review_leaves_the_order_unchanged(api, held_order_id):
    # Passes today: the 500 above happens inside a transaction, which rolls back.
    before = api.get(f"/orders/{held_order_id}").body
    body = REVIEW | {
        "stops": [REVIEW["stops"][0] | {"windowStart": "next Tuesday"}, REVIEW["stops"][1]]
    }

    api.patch(f"/orders/{held_order_id}/review", body)

    assert api.get(f"/orders/{held_order_id}").body == before
