# agent-qa-audit

**Result:** 57 live runs on `gemini-3.5-flash-lite`: 9 wrong answers auto-accepted (21.5 t read as 47 lbs, an injected address, a missed weight conflict), 6 more with ambiguous dates (5 of them read as past dates), 3 of 19 emails answered differently between identical runs, and 2 API bugs (approve race in 15/15 pairs, a 500 instead of 400). 13 defect reports in [FINDINGS.md](FINDINGS.md).

```bash
uv sync
```

```bash
unset ANTHROPIC_BASE_URL; SERVICE_DIR=../freight-order-intake DATABASE_URL=postgres://postgres:postgres@localhost:5432/intake_audit PORT=3000 node tools/fake_model_server.mjs
```

```bash
uv run pytest
```

That runs the fake-model tests (11 pass, 2 xfail = the known bugs): no key, no network, no cost,
about 15 seconds. The live tests are skipped unless `AUDIT_MODE=live`; see "Live run" below.

Before the commands: clone the service next to this folder and build it (`npm ci && npm run build`),
create a PostgreSQL database `intake_audit` and migrate it with the service (`npm run db:migrate`),
and install [uv](https://docs.astral.sh/uv/).

## What this is

A black-box QA audit of [freight-order-intake](https://github.com/adilet0212/freight-order-intake),
an email-to-order service with one LLM call in the middle, tested over HTTP only.

- How it was tested and why: [TEST_STRATEGY.md](TEST_STRATEGY.md)
- What it found, with repro steps and fixes: [FINDINGS.md](FINDINGS.md)

## What's here

| Path | What |
|---|---|
| `tests/test_input_validation.py` | Over-long or empty bodies get 400 and aren't stored; the exact 20,000-character boundary |
| `tests/test_idempotency.py` | Same Message-ID, same content, or 5 simultaneous copies → one order |
| `tests/test_outage_regression.py` | Provider outage → 201 `extraction_failed`, email kept; a re-send re-extracts in place |
| `tests/test_known_bugs.py` | Approve race and PATCH 500, written as the *correct* behaviour and marked `xfail` |
| `tests/test_live_invariants.py` | Real model, 19 emails × 3 runs: shape, injections, missing fields, gate rules, consistency |
| `tools/fake_model_server.mjs` | The service with a scripted fake model; `[fake-model: outage]` in an email makes the fake fail |
| `tools/live_model_server.mjs` | The service with the real model behind a call counter: logs every attempt, hard cap, stops on 429 |
| `tools/score_live.py` | Turns saved live answers into the results table in FINDINGS.md |
| `audit/` | Loading emails and expectations, response-shape check, field comparison, gate rules |
| `data/raw_emails/` | 21 test emails: injections, unit traps, contradictions, multi-stop, Russian, 49k chars… |
| `data/expected/` | Expected outcomes: the 4 behind the headline findings are reviewed; the other 17 are marked **DRAFT** |
| `.github/workflows/ci.yml` | ruff + the fake-model tests on every push. Never the live tests |

## Live run

```bash
unset ANTHROPIC_BASE_URL; SERVICE_DIR=../freight-order-intake DATABASE_URL=postgres://postgres:postgres@localhost:5432/intake_audit MAX_MODEL_CALLS=90 CALL_LOG=../_logs/live/model_calls.jsonl PORT=3000 node tools/live_model_server.mjs
```

```bash
AUDIT_MODE=live uv run pytest tests/test_live_invariants.py && uv run python -m tools.score_live
```

The model and key come from the service's `.env` (never printed). POSTs are at least 10 s apart.
Answers are cached in `../_logs/live/`, so re-running the tests costs nothing; set
`AUDIT_LIVE_TAG` to something new for a fresh set of calls.
