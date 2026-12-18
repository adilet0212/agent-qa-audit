"""Checks that an order response has the documented shape (README + order.schema.ts).

Returns a list of problems; an empty list means the shape is valid.
"""

import re
import uuid

STATUSES = {"auto_accepted", "needs_review", "not_an_order", "extraction_failed", "approved"}
EQUIPMENT = {"dry_van", "reefer", "flatbed", "other"}
COMMODITY_TYPES = {"bundle", "carton", "skid", "package", "container"}
CURRENCIES = {"USD", "CAD"}
LOCAL_MINUTE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")


def _is(value, kinds, nullable=False):
    return (nullable and value is None) or (
        isinstance(value, kinds) and not isinstance(value, bool)
    )


def order_shape_problems(order) -> list[str]:
    if not isinstance(order, dict):
        return [f"body is not a JSON object: {type(order).__name__}"]
    p = []

    def need(field, ok, what):
        if field not in order:
            p.append(f"missing field {field}")
        elif not ok(order[field]):
            p.append(f"{field} should be {what}, got {order[field]!r}"[:200])

    def is_uuid(v):
        try:
            uuid.UUID(str(v))
            return isinstance(v, str)
        except ValueError:
            return False

    need("id", is_uuid, "a UUID string")
    need("status", lambda v: v in STATUSES, f"one of {sorted(STATUSES)}")
    need(
        "reviewReasons",
        lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v),
        "a list of strings",
    )
    for f in (
        "messageId",
        "emailSubject",
        "emailBody",
        "emailReceivedAt",
        "promptVersion",
        "createdAt",
    ):
        need(f, lambda v: isinstance(v, str), "a string")
    for f in ("customerName", "referenceNumber", "specialInstructions", "reviewedAt"):
        need(f, lambda v: _is(v, str, nullable=True), "a string or null")
    need(
        "equipmentType",
        lambda v: v is None or v in EQUIPMENT,
        f"null or one of {sorted(EQUIPMENT)}",
    )
    need("rateAmount", lambda v: _is(v, (int, float), nullable=True), "a number or null")
    need("rateCurrency", lambda v: v is None or v in CURRENCIES, "null, USD or CAD")
    for f in ("latencyMs", "inputTokens", "outputTokens"):
        need(f, lambda v: _is(v, int) and v >= 0, "a whole number >= 0")
    if "rawExtraction" not in order:
        p.append("missing field rawExtraction")

    stops = order.get("stops")
    if not isinstance(stops, list):
        p.append("stops should be a list")
        stops = []
    for i, s in enumerate(stops):
        if s.get("type") not in ("pickup", "delivery"):
            p.append(f"stops[{i}].type should be pickup or delivery")
        for f in ("companyName", "street", "city", "region", "postalCode"):
            if not _is(s.get(f), str, nullable=True):
                p.append(f"stops[{i}].{f} should be a string or null")
        for f in ("windowStart", "windowEnd"):
            v = s.get(f)
            if v is not None and not (isinstance(v, str) and LOCAL_MINUTE.match(v)):
                p.append(f"stops[{i}].{f} should be YYYY-MM-DDTHH:mm or null, got {v!r}")

    commodities = order.get("commodities")
    if not isinstance(commodities, list):
        p.append("commodities should be a list")
        commodities = []
    for i, c in enumerate(commodities):
        if not _is(c.get("description"), str, nullable=True):
            p.append(f"commodities[{i}].description should be a string or null")
        for f in ("quantity", "weightLbs"):
            v = c.get(f)
            if not (v is None or (_is(v, int) and v > 0)):
                p.append(f"commodities[{i}].{f} should be a whole number > 0 or null, got {v!r}")
        if c.get("commodityType") not in COMMODITY_TYPES | {None}:
            p.append(f"commodities[{i}].commodityType not in the enum: {c.get('commodityType')!r}")

    # Status-dependent shape (README "Statuses").
    status = order.get("status")
    if status in ("not_an_order", "extraction_failed") and (stops or commodities):
        p.append(f"{status} order should have no stops or commodities")
    reasons = order.get("reviewReasons")
    if status == "auto_accepted" and reasons:
        p.append("an auto_accepted order should have no reviewReasons")
    if status in ("needs_review", "extraction_failed") and not reasons:
        p.append(f"a {status} order should say why in reviewReasons")
    return p
