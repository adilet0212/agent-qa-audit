"""Shared pytest fixtures. pytest loads this file automatically before any test runs.

Every fixture here is about *talking to* the service. None of them decides what a correct
answer is: that belongs in the tests.

Two modes, chosen with AUDIT_MODE (default "fake"):
- fake: the API runs with tools/fake_model_server.mjs. Tests marked `live` are skipped.
- live: the API runs with tools/live_model_server.mjs (a real model). Tests marked `fake` are
  skipped. POST /emails calls are paced (AUDIT_MIN_INTERVAL_S, default 10 s) to stay under the
  provider's rate limits, and every live response is saved under AUDIT_LIVE_DIR.
"""

import json
import os
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pytest
import requests

from audit.emails import load_raw

# A model call can take a while, and the service retries a failing provider 3 times with a
# 30 s timeout each, so one POST /emails can take ~90 s. Wait a bit longer than that.
REQUEST_TIMEOUT_S = 120

MODE = os.environ.get("AUDIT_MODE", "fake")
# Seconds between two POST /emails in live mode: 10 s = at most 6 requests a minute.
MIN_INTERVAL_S = float(os.environ.get("AUDIT_MIN_INTERVAL_S", "10" if MODE == "live" else "0"))
# Where live responses are saved, and the tag that makes their message ids unique per night.
LIVE_DIR = Path(os.environ.get("AUDIT_LIVE_DIR", "../_logs/live"))
LIVE_TAG = os.environ.get("AUDIT_LIVE_TAG", "night2")
LIVE_RUNS = 3  # each email is sent this many times, with different message ids


@dataclass
class ApiResult:
    """One HTTP answer, reduced to what a black-box check can look at."""

    status_code: int
    body: Any  # the parsed JSON body, or the raw text if the body was not JSON
    elapsed_s: float  # wall-clock time of the request, in seconds


def _parse(response: requests.Response) -> ApiResult:
    try:
        body = response.json()
    except ValueError:  # not JSON (e.g. an HTML error page): keep the text instead
        body = response.text
    return ApiResult(response.status_code, body, response.elapsed.total_seconds())


def pytest_collection_modifyitems(config, items):
    """Skip tests that need the other kind of server."""
    for item in items:
        if MODE == "live" and "fake" in item.keywords:
            item.add_marker(pytest.mark.skip(reason="needs the fake-model server"))
        if MODE != "live" and "live" in item.keywords:
            item.add_marker(pytest.mark.skip(reason="needs a real model (AUDIT_MODE=live)"))


@pytest.fixture(scope="session")
def base_url() -> str:
    """Where the API runs. Override with AUDIT_BASE_URL, e.g. http://localhost:3001."""
    return os.environ.get("AUDIT_BASE_URL", "http://localhost:3000").rstrip("/")


@pytest.fixture(scope="session")
def http() -> Iterator[requests.Session]:
    """One HTTP session for the whole run, so connections are reused."""
    with requests.Session() as session:
        yield session


_last_post = [0.0]
_pace_lock = threading.Lock()


def _pace():
    """In live mode, wait so that two POST /emails are at least MIN_INTERVAL_S apart."""
    with _pace_lock:
        wait = _last_post[0] + MIN_INTERVAL_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_post[0] = time.monotonic()


@pytest.fixture(scope="session")
def post_email(base_url, http):
    """Returns a function: post_email(email_dict) -> ApiResult for POST /emails.

    `email_dict` is the JSON body as the API takes it:
    subject, body, receivedAt (ISO 8601 with offset), and optionally messageId.
    """

    def _post(email: dict) -> ApiResult:
        _pace()
        response = http.post(f"{base_url}/emails", json=email, timeout=REQUEST_TIMEOUT_S)
        result = _parse(response)
        if MODE == "live":  # keep every live answer, whichever test sent it
            LIVE_DIR.mkdir(parents=True, exist_ok=True)
            line = {"messageId": email.get("messageId"), "subject": email.get("subject")}
            line |= {"status_code": result.status_code, "elapsed_s": result.elapsed_s}
            line["body"] = result.body
            with open(LIVE_DIR / f"{LIVE_TAG}__all_posts.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        return result

    return _post


@pytest.fixture(scope="session")
def post_email_n_times(post_email):
    """Returns a function: post_email_n_times(email_dict, n) -> list[ApiResult].

    Sends the exact same body n times, one after another (not at the same time), and
    returns every answer in order. Note: the service dedupes by messageId (or by a hash of
    receivedAt + subject + body), so repeats of one input are not independent model calls.
    """

    def _post_n(email: dict, n: int) -> list[ApiResult]:
        return [post_email(email) for _ in range(n)]

    return _post_n


@pytest.fixture(scope="session")
def api(base_url, http):
    """Plain GET/PATCH helpers: api.get(path), api.patch(path, json)."""

    class Api:
        def get(self, path: str) -> ApiResult:
            return _parse(http.get(f"{base_url}{path}", timeout=REQUEST_TIMEOUT_S))

        def patch(self, path: str, body: dict) -> ApiResult:
            return _parse(http.patch(f"{base_url}{path}", json=body, timeout=REQUEST_TIMEOUT_S))

    return Api()


@pytest.fixture
def new_message_id():
    """Returns a function giving a fresh Message-ID each call, so tests don't collide."""
    return lambda label="test": f"<audit-{label}-{uuid.uuid4()}@example.com>"


@pytest.fixture(scope="session")
def live_result(post_email):
    """Returns a function: live_result(name, run) -> ApiResult, for raw email `name`, run 1..3.

    Each (name, run) is sent once with its own Message-ID, then cached on disk in LIVE_DIR.
    Re-running the tests reads the cache instead of calling the model again; change
    AUDIT_LIVE_TAG to make a fresh set of calls.
    """
    LIVE_DIR.mkdir(parents=True, exist_ok=True)

    def _get(name: str, run: int) -> ApiResult:
        path = LIVE_DIR / f"{LIVE_TAG}__{name}__run{run}.json"
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
            return ApiResult(**saved["result"])
        email = load_raw(name) | {"messageId": f"<audit-{LIVE_TAG}-{name}-run{run}@example.com>"}
        sent_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        result = post_email(email)
        record = {"email": name, "run": run, "sent_at": sent_at, "request": email}
        record["result"] = asdict(result)
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        return result

    return _get
