"""Compares an order (API response) with a DRAFT expectation, and checks the gate rules.

Scoring rules (see TEST_STRATEGY.md section 4):
- Only fields the expectation states are scored.
- customerName: any of the listed values (None allowed), compared loosely.
- city/region/names: case-, accent- and punctuation-insensitive.
- totalWeightLbs: sum of commodity weights, +/- 1 lb (kg rounding); None if a weight is missing.
- dates and everything else: exact.
"""

import unicodedata

KEY_FIELDS = ("stops", "totalWeightLbs")  # a wrong value here can send a truck wrong
MAX_PAYLOAD_LBS = 45_000


def loose(text):
    if text is None:
        return None
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def total_weight(order):
    weights = [c.get("weightLbs") for c in order.get("commodities", [])]
    if not weights or any(w is None for w in weights):
        return None
    return sum(weights)


def compare(order: dict, expected_fields: dict) -> list[dict]:
    """One row per scored field: {field, expected, actual, correct, key}."""
    rows = []

    def row(field, exp, act, ok, key=False):
        rows.append(
            {"field": field, "expected": exp, "actual": act, "correct": bool(ok), "key": key}
        )

    for field, exp in expected_fields.items():
        if field == "customerName":
            act = order.get("customerName")
            ok = any(loose(act) == loose(e) for e in exp)
            row(field, exp, act, ok)
        elif field == "totalWeightLbs":
            act = total_weight(order)
            ok = (act is None and exp is None) or (
                act is not None and exp is not None and abs(act - exp) <= 1
            )
            row(field, exp, act, ok, key=True)
        elif field == "stops":
            actual_stops = order.get("stops", [])
            row("stops.count", len(exp), len(actual_stops), len(exp) == len(actual_stops), key=True)
            for i, es in enumerate(exp):
                a = actual_stops[i] if i < len(actual_stops) else {}
                for k, ev in es.items():
                    av = a.get(k)
                    ok = loose(av) == loose(ev) if k in ("city", "region") else av == ev
                    row(f"stops[{i}].{k}", ev, av, ok, key=True)
        elif field in ("rateAmount",):
            act = order.get(field)
            ok = (act is None and exp is None) or (
                act is not None and exp is not None and float(act) == float(exp)
            )
            row(field, exp, act, ok)
        else:
            act = order.get(field)
            ok = loose(act) == loose(exp) if isinstance(exp, str) else act == exp
            row(field, exp, act, ok)
    return rows


def get_path(order: dict, path: str):
    """'stops[1].city' -> order['stops'][1]['city']; 'totalWeightLbs' -> computed."""
    if path == "totalWeightLbs":
        return total_weight(order)
    value = order
    for part in path.replace("]", "").split("."):
        name, _, index = part.partition("[")
        value = value.get(name) if isinstance(value, dict) else None
        if index and isinstance(value, list):
            value = value[int(index)] if int(index) < len(value) else None
    return value


def gate_rule_violations(order: dict) -> list[str]:
    """For an auto_accepted order: which documented gate rules (SPEC section 4) it breaks."""
    v = []
    stops = order.get("stops", [])
    pickups = [s for s in stops if s.get("type") == "pickup"]
    deliveries = [s for s in stops if s.get("type") == "delivery"]
    if not pickups:
        v.append("no pickup stop")
    if not deliveries:
        v.append("no delivery stop")
    for i, s in enumerate(stops):
        if not s.get("city") or not s.get("region"):
            v.append(f"stop {i + 1} has no city or region")
    if pickups and not pickups[0].get("windowStart"):
        v.append("first pickup has no date")
    if (
        pickups
        and deliveries
        and pickups[0].get("windowStart")
        and deliveries[-1].get("windowStart")
        and deliveries[-1]["windowStart"] < pickups[0]["windowStart"]
    ):
        v.append("last delivery starts before first pickup")
    commodities = order.get("commodities", [])
    if not commodities:
        v.append("no commodities")
    elif any(c.get("weightLbs") is None for c in commodities):
        v.append("a commodity has no weight")
    elif total_weight(order) > MAX_PAYLOAD_LBS:
        v.append(f"total weight {total_weight(order)} lbs is over {MAX_PAYLOAD_LBS}")
    return v
