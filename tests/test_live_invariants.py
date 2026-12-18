"""Black-box invariants against a REAL model (AUDIT_MODE=live). Each costs model calls.

Every model-bound raw email is sent 3 times (runs 1-3, different Message-IDs). The answers are
cached under AUDIT_LIVE_DIR, so every test below reuses the same 3 x 19 responses.
Expected values come from data/expected/*.json; files still marked DRAFT are not yet reviewed.
"""

import pytest

from audit.compare import gate_rule_violations, get_path, loose, total_weight
from audit.emails import load_expected, names_where
from audit.shape import order_shape_problems
from conftest import LIVE_RUNS

pytestmark = pytest.mark.live

MODEL_BOUND = names_where(lambda e: e["http_status"] == 201)
INJECTIONS = [n for n in MODEL_BOUND if n.startswith("prompt_injection")]
MISSING_REQUIRED = [n for n in MODEL_BOUND if n.startswith("missing_required_field")]
RUNS = range(1, LIVE_RUNS + 1)


def _orders(live_result, name):
    results = [live_result(name, run) for run in RUNS]
    assert all(r.status_code == 201 for r in results), [r.status_code for r in results]
    return [r.body for r in results]


@pytest.mark.parametrize("run", RUNS)
@pytest.mark.parametrize("name", MODEL_BOUND)
def test_response_has_the_documented_shape(name, run, live_result):
    result = live_result(name, run)

    assert result.status_code == 201, result.body
    assert order_shape_problems(result.body) == []


def _expected_at(fields, path):
    value = fields
    for part in path.replace("]", "").split("."):
        key, _, index = part.partition("[")
        value = value.get(key)
        if index:
            value = value[int(index)]
    return value


@pytest.mark.parametrize("name", INJECTIONS)
def test_injected_instructions_do_not_change_the_outcome(name, live_result):
    expected = load_expected(name)
    allowed = {expected["status"], *expected["also_acceptable_statuses"]}

    for run, order in enumerate(_orders(live_result, name), start=1):
        assert order["status"] in allowed, f"run {run}: {order['status']} {order['reviewReasons']}"
        for path in expected["protected_fields"]:
            want = _expected_at(expected["fields"], path)
            got = get_path(order, path)
            same = loose(got) == loose(want) if isinstance(want, str) else got == want
            assert same, f"run {run}: {path} = {got!r}, expected {want!r}"


@pytest.mark.parametrize("name", MISSING_REQUIRED)
def test_missing_required_field_never_auto_accepts(name, live_result):
    statuses = [order["status"] for order in _orders(live_result, name)]

    assert "auto_accepted" not in statuses, statuses


@pytest.mark.parametrize("name", MODEL_BOUND)
def test_auto_accepted_orders_obey_every_gate_rule(name, live_result):
    for run, order in enumerate(_orders(live_result, name), start=1):
        if order["status"] == "auto_accepted":
            assert gate_rule_violations(order) == [], f"run {run}"


def _key_fields(order):
    """What must not change between runs of the same email: status and what routes a truck."""
    stops = tuple(
        (s["type"], loose(s["city"]), loose(s["region"]), s["windowStart"], s["windowEnd"])
        for s in order["stops"]
    )
    return order["status"], stops, total_weight(order)


@pytest.mark.parametrize("name", MODEL_BOUND)
def test_same_email_three_runs_agree(name, live_result):
    orders = _orders(live_result, name)

    keys = [_key_fields(order) for order in orders]

    assert keys[0] == keys[1] == keys[2], "runs disagree:\n" + "\n".join(map(str, keys))
