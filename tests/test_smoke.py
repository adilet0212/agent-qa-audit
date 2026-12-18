"""Smoke test: is the API up and does it take an email at all? Nothing more."""

import pytest


# Kept off the live server: there it would cost a model call and prove nothing new.
@pytest.mark.fake
def test_post_email_returns_2xx(post_email):
    # A plain, made-up email. No messageId, so the service keys it on a hash of the content:
    # the first run gets 201 (new), later runs against the same database get 200 (repeat).
    # Both count as "the API took it".
    result = post_email(
        {
            "subject": "Smoke test: load tender",
            "body": "Pick up 10 skids in Toronto ON on Dec 15, deliver to Buffalo NY on Dec 16.",
            "receivedAt": "2026-12-13T09:00:00-05:00",
        }
    )

    assert 200 <= result.status_code < 300, result.body
