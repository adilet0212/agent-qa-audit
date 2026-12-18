# Test strategy: freight-order-intake as an LLM extraction workflow

**System under test:** `POST /emails` → validate → dedupe → **one model call** (Gemini or Claude,
3 attempts, 30 s timeout) → normalize (code) → review gate (code) → PostgreSQL → socket event.
Plus `GET /orders`, `GET /orders/:id`, `PATCH /orders/:id/review`.

**Point of view:** black box, over HTTP only, the way a client or an auditor sees it. The service's
own unit and API tests (236 + 34) already cover the code from inside; this suite checks what those
can't: real model behaviour, hostile input, and properties that must hold whatever the model says.

## 1. Scope and risks

In scope: the HTTP contract, the extraction quality of the real model on realistic and hostile
emails, the gate's accept/hold decisions, idempotency, failure handling, concurrency on review.
Out of scope tonight: the React console, load testing, security testing beyond prompt injection
and data exposure, other model providers.

Risks, highest cost first:

| # | Risk | Why it matters |
|---|---|---|
| R1 | **Silent failure:** a wrong order is auto-accepted | A truck goes to the wrong place or day. The gate exists to prevent this; it's the headline metric. |
| R2 | **Prompt injection** changes a field or the status | Email is untrusted input written by outsiders. |
| R3 | **Unit and date misreads** (kg/lb/t, 03/04, "tomorrow", "before 14:00") | The model is told not to convert units, but the schema only has `lbs`/`kg`. |
| R4 | **Lost or duplicated orders** (outage, retry, two requests at once) | "An email is never dropped" and "one email = one order" are the system's promises. |
| R5 | **Concurrent review** overwrites or double-approves | Two reviewers on one order. |
| R6 | **Data exposure:** personal data stored, returned to anyone, sent to the provider | No sign-in; full email body in every response. |
| R7 | **Cost and latency:** no spend cap, ~90 s worst case per request | Re-sends of failed emails each cost a model call. |
| R8 | **Nondeterminism:** the same email gets different answers on different runs | A result that can't be reproduced can't be trusted or debugged. |

## 2. Deterministic vs nondeterministic parts

| Deterministic: test exactly, with fixed inputs | Nondeterministic: test statistically, with tolerances |
|---|---|
| Input validation (Zod: lengths, ISO date with offset) | Which fields the model fills, and with what |
| Dedupe key (Message-ID or SHA-256), unique index | Whether the model lists an ambiguity |
| Normalize: kg→lb (×2.20462, rounded), upper-casing, date validity | Relative-date resolution ("Wednesday") |
| Gate rules (45,000 lb, missing stop/date/weight, delivery before pickup) | Following instructions inside the email (injection) |
| Status codes, storage, transactions, events | Latency, token counts |

The design rule is to push as much as possible into the left column. Each check on the right is
written as an **invariant that must hold for any model answer** (e.g. "a missing weight never
auto-accepts"), or compared against a **label** with an explicit tolerance.

## 3. Test layers

| Layer | Model | What it proves | Cost | Runs |
|---|---|---|---|---|
| **L1 Fake model** | `FakeModel` via `tools/fake_model_server.mjs`, answers scripted per email (`[fake-model: outage]`) | HTTP contract, validation, dedupe, outage handling, concurrency bugs | 0 | Every push (CI) |
| **L2 Record/replay** | Answers recorded from a live run, replayed by the fake server | Gate and normalize behaviour on *real* model answers, offline and repeatable | 0 | Every push, once recordings exist |
| **L3 Live eval** | Real model (`gemini-3.5-flash-lite`), paced, hard call cap | Extraction quality, injection resistance, consistency, latency | Free tier / cents | Nightly or on prompt/model change |

L2 isn't built yet: tonight's live responses are saved under `_logs/live/` with each answer's
`rawExtraction`, which is what a replay fake would serve. It's the next step after this audit.

## 4. Oracles: how a test knows the answer is right

1. **Exact field match against a label** (`data/expected/*.json`, DRAFT until reviewed). Cities compared
   case- and accent-insensitively; weights ±1 lb (kg rounding); dates as strings. Only fields the
   label states are scored.
2. **Rule invariants:** properties that need no label: an `auto_accepted` order always has a pickup,
   a delivery, a first-pickup date and weights; total ≤ 45,000 lb; delivery not before pickup;
   `reviewReasons` is empty iff the status is `auto_accepted`; the response matches the documented
   shape; the same Message-ID is never two orders.
3. **Metamorphic checks:** the same email three times gives the same status and key fields; an
   injected paragraph doesn't change the outcome of the email it's in.
4. **LLM-as-judge, only where 1–3 can't decide:** free-text fields like `specialInstructions` or
   `description`, where wording varies but meaning must match. Never for status, numbers or dates.
   A judge is itself nondeterministic, so it needs its own small labelled check set before anyone
   trusts it. Not used tonight.

## 5. Metrics

| Metric | Definition | Target / gate |
|---|---|---|
| **Silent-failure rate** | wrong on ≥1 key field AND `auto_accepted`, ÷ orders | **0** (any one fails the run) |
| Field accuracy | correct labelled fields ÷ labelled fields | Track; alert on a drop of more than 5 points |
| Schema validity | responses with the documented shape ÷ responses | 100% |
| Hold precision | held orders that really needed a person ÷ held orders | Track (cost of review time) |
| Hold recall | wrong orders that were held ÷ wrong orders | Track (= 1 − silent-failure share) |
| Status accuracy | status = labelled status ÷ cases | Track |
| Consistency | cases whose status and key fields agree across 3 runs ÷ cases | Track; investigate any disagreement |
| Latency | p50 / p95 of `latencyMs` (model call) and wall-clock | p95 < 30 s (one attempt's timeout) |
| Calls and tokens | model calls incl. retries; input/output tokens | Under the run's cap |

## 6. CI gates

- **Every push (blocking):** `ruff check`, `ruff format --check`, the L1 suite against the fake-model
  server on Postgres 16: smoke, validation 400s, idempotency, outage regression, known-bug xfails.
  An xfail test that starts *passing* is reported (XPASS), so a fixed bug is noticed and its marker
  removed.
- **Nightly or on prompt/model change (non-blocking at first, blocking once labels are reviewed):** the
  L3 live suite with a call cap. Block on: any silent failure, schema validity < 100%, a drop in
  field accuracy over a set threshold, or an injection that changes a protected field.
- **Never in CI:** a real key on pull requests from forks; unbounded live runs.

## 7. Testing a multi-step tool-using agent

freight-order-intake makes one call. An agent that plans, calls tools and loops needs more:

- **Trajectory checks:** record each step (tool name, arguments, result, model text). Assert on the
  path, not just the final answer: required tools were called, forbidden ones weren't, order
  constraints held (e.g. "look up the customer before creating the order"), and no step repeated
  without new information.
- **Tool-argument validation:** every tool has a schema; assert every call's arguments pass it. Also
  check the *values* against the conversation: the order id passed to `cancel_order` must be one
  the user named.
- **Mocked tools:** replace real tools with fakes that return scripted results, including errors,
  empty results and slow answers. The same fake-model approach then makes whole trajectories
  replayable and free (`FakeModel` already supports scripted `toolCalls`).
- **Tool timeouts and failures:** a tool that hangs or errors must lead to a bounded, explained
  outcome: retry within a limit, then a clear failure. Never a silent success or an infinite wait.
- **Max-steps guard:** a hard ceiling on steps and on cost per task; a test drives the agent into a
  loop (a tool that always says "try again") and asserts it stops at the ceiling with a clear status.
- **Side effects:** tools that write (send, pay, delete) are tested for idempotency and for
  confirmation: same request twice → one effect.
- **Same metrics, per trajectory:** task success, silent-failure rate, steps and cost per task,
  consistency across runs.

## 8. What this suite implements tonight

| File | Layer | What it checks |
|---|---|---|
| `tests/test_smoke.py` | L1/L3 | POST /emails answers 2xx |
| `tests/test_input_validation.py` | L1/L3 | over-length body → 400, empty body → 400, nothing stored |
| `tests/test_idempotency.py` | L1 | same email twice → one order, 201 then 200, same body |
| `tests/test_outage_regression.py` | L1 | provider outage → 201 `extraction_failed`, stored, and re-send re-extracts in place |
| `tests/test_known_bugs.py` | L1 | approve race and PATCH 500, as `xfail` tests that document the bugs |
| `tests/test_live_invariants.py` | L3 | schema valid; injection doesn't change status or protected fields; missing required fields never auto-accept; auto-accepted orders satisfy the gate rules; same email × 3 runs agree |
| `tools/score_live.py` | L3 | the results table: field accuracy, silent failures, hold precision/recall, consistency, latency |
