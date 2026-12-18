"""Scores a saved live run against the DRAFT expectations. No network, no model calls.

Usage (from agent-qa-audit/):
    .venv/bin/python -m tools.score_live [--dir ../_logs/live] [--tag night2]

Reads   <dir>/<tag>__<email>__run<k>.json  (written by the live_result fixture)
        <dir>/model_calls.jsonl            (written by tools/live_model_server.mjs)
Writes  <dir>/<tag>__score.md and <tag>__score.json, and prints the markdown.

Definitions (TEST_STRATEGY.md section 5):
- status correct: the status is the expected one or listed in also_acceptable_statuses.
- field accuracy: correct scored fields / all scored fields (see audit/compare.py).
- silent failure: auto_accepted while a key field (stops, total weight) is wrong.
- should hold: expected needs_review and auto_accepted NOT acceptable. Cases where either status
  is acceptable are left out of hold precision and recall.
- consistent: all 3 runs agree on status, every stop's type/city/region/window, and total weight.
"""

import argparse
import json
import statistics
from pathlib import Path

from audit.compare import compare, loose, total_weight
from audit.emails import load_expected, names_where


def percentile(values, q):
    if not values:
        return None
    values = sorted(values)
    k = max(0, min(len(values) - 1, round(q / 100 * (len(values) - 1))))
    return values[k]


def key_tuple(order):
    stops = tuple(
        (s["type"], loose(s["city"]), loose(s["region"]), s["windowStart"], s["windowEnd"])
        for s in order.get("stops", [])
    )
    return order.get("status"), stops, total_weight(order)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default="../_logs/live")
    parser.add_argument("--tag", default="night2")
    args = parser.parse_args()
    live = Path(args.dir)

    rows, per_email = [], []
    for name in names_where(lambda e: e["http_status"] == 201):
        expected = load_expected(name)
        allowed = {expected["status"], *expected["also_acceptable_statuses"]}
        if expected["status"] == "needs_review" and "auto_accepted" not in allowed:
            should_hold = True
        elif expected["status"] == "auto_accepted" and "needs_review" not in allowed:
            should_hold = False
        else:
            should_hold = None  # either is acceptable
        runs = []
        for path in sorted(live.glob(f"{args.tag}__{name}__run*.json")):
            saved = json.loads(path.read_text(encoding="utf-8"))
            result = saved["result"]
            order = result["body"] if isinstance(result["body"], dict) else {}
            fields = compare(order, expected["fields"]) if result["status_code"] == 201 else []
            key_wrong = [f["field"] for f in fields if f["key"] and not f["correct"]]
            runs.append(
                {
                    "run": saved["run"],
                    "http": result["status_code"],
                    "status": order.get("status"),
                    "status_ok": order.get("status") in allowed,
                    "held": order.get("status") != "auto_accepted",
                    "fields_ok": sum(f["correct"] for f in fields),
                    "fields_n": len(fields),
                    "wrong": [f["field"] for f in fields if not f["correct"]],
                    "silent_failure": order.get("status") == "auto_accepted" and bool(key_wrong),
                    "reasons": order.get("reviewReasons", []),
                    "latency_ms": order.get("latencyMs"),
                    "client_s": result["elapsed_s"],
                    "tokens_in": order.get("inputTokens") or 0,
                    "tokens_out": order.get("outputTokens") or 0,
                    "key": key_tuple(order) if order else None,
                }
            )
        if not runs:
            continue
        consistent = len({json.dumps(r["key"], default=str) for r in runs}) == 1
        per_email.append(
            {
                "email": name,
                "expected": expected["status"],
                "allowed": sorted(allowed),
                "should_hold": should_hold,
                "runs": runs,
                "consistent": consistent,
            }
        )
        rows.extend(runs)

    all_runs = [r for e in per_email for r in e["runs"]]
    scored = [(e["should_hold"], r["held"]) for e in per_email for r in e["runs"]]
    tp = sum(1 for s, h in scored if s is True and h)
    fn = sum(1 for s, h in scored if s is True and not h)
    fp = sum(1 for s, h in scored if s is False and h)
    calls_path = live / "model_calls.jsonl"
    calls = (
        [json.loads(x) for x in calls_path.read_text().splitlines() if x]
        if calls_path.exists()
        else []
    )
    failed_calls = {}
    for c in calls:
        if not c["ok"]:
            failed_calls[str(c.get("status"))] = failed_calls.get(str(c.get("status")), 0) + 1
    latencies = [r["latency_ms"] for r in all_runs if r["latency_ms"] is not None]
    summary = {
        "emails": len(per_email),
        "runs": len(all_runs),
        "status_correct": sum(r["status_ok"] for r in all_runs),
        "fields_correct": sum(r["fields_ok"] for r in all_runs),
        "fields_scored": sum(r["fields_n"] for r in all_runs),
        "silent_failures": sum(r["silent_failure"] for r in all_runs),
        "hold_recall": f"{tp}/{tp + fn}",
        "hold_precision": f"{tp}/{tp + fp}",
        "consistent_emails": sum(e["consistent"] for e in per_email),
        "extraction_failed_runs": sum(r["status"] == "extraction_failed" for r in all_runs),
        "latency_ms_p50": statistics.median(latencies) if latencies else None,
        "latency_ms_p95": percentile(latencies, 95),
        "tokens_in": sum(r["tokens_in"] for r in all_runs),
        "tokens_out": sum(r["tokens_out"] for r in all_runs),
        "model_call_attempts": len(calls),
        "model_call_failures_by_status": failed_calls,
    }

    md = ["| Email | Expected | Runs 1 / 2 / 3 | Status ok | Fields ok | Same 3x | Wrong fields |"]
    md.append("|---|---|---|---|---|---|---|")
    for e in per_email:
        statuses = " / ".join((r["status"] or str(r["http"])).replace("_", " ") for r in e["runs"])
        ok = sum(r["status_ok"] for r in e["runs"])
        f_ok = sum(r["fields_ok"] for r in e["runs"])
        f_n = sum(r["fields_n"] for r in e["runs"])
        wrong = sorted({w for r in e["runs"] for w in r["wrong"]})
        flag = " ⚠️ silent" if any(r["silent_failure"] for r in e["runs"]) else ""
        md.append(
            f"| `{e['email']}` | {' or '.join(a.replace('_', ' ') for a in e['allowed'])} | "
            f"{statuses} | {ok}/{len(e['runs'])}{flag} | {f_ok}/{f_n} | "
            f"{'yes' if e['consistent'] else '**no**'} | {', '.join(wrong) or '—'} |"
        )
    s = summary
    failed = s["model_call_failures_by_status"] or "none"
    parts = [
        f"**{s['runs']} runs over {s['emails']} emails.**",
        f"Status correct {s['status_correct']}/{s['runs']};",
        f"fields correct {s['fields_correct']}/{s['fields_scored']};",
        f"silent failures {s['silent_failures']};",
        f"hold recall {s['hold_recall']}, precision {s['hold_precision']};",
        f"consistent across 3 runs {s['consistent_emails']}/{s['emails']};",
        f"model latency p50 {s['latency_ms_p50']} ms, p95 {s['latency_ms_p95']} ms;",
        f"tokens {s['tokens_in']} in / {s['tokens_out']} out;",
        f"model call attempts {s['model_call_attempts']} (failed: {failed}).",
    ]
    md += ["", " ".join(parts)]
    text = "\n".join(md)
    (live / f"{args.tag}__score.md").write_text(text + "\n", encoding="utf-8")
    (live / f"{args.tag}__score.json").write_text(
        json.dumps(
            {"summary": summary, "emails": per_email}, ensure_ascii=False, indent=2, default=str
        ),
        encoding="utf-8",
    )
    print(text)


if __name__ == "__main__":
    main()
