# Round 2 — LLM Program Author (real model → checked restricted program)

Status: **implemented and evidenced with one real model call** (no template).
Owner: `llm-author` (round-2 teammate). Date: 2026-12-01.
Files: `src/flexcell/flexcell_agent/llm_author.py`,
`src/flexcell/flexcell_agent/test/test_llm_author.py`,
`scripts/llm_author/**`, this document.

---

## 0. Bottom line (numbers, not adjectives)

| Item | Value |
| --- | --- |
| Model that authored the program | `deepseek-flash` (official endpoint `https://api.deepseek.com/chat/completions`) |
| Real HTTP calls | **1** (attempt 1 of 3; succeeded first try, no retry needed) |
| Tokens reported by the provider | prompt **3553**, completion **647**, total **4200** (`tokens_complete: true`) |
| Cost settled in the RMB ledger | **12 282 microyuan = 0.012282 CNY** (peak/uncached upper bound) |
| Ledger movement (read-only check) | committed 598 400 → **610 682** microyuan of the 5 000 000 limit |
| Provider request id | `821e8c91-08b0-4d5b-b4a2-19b60a6bea3c` |
| Latency (server-measured client side) | 3 686 ms (whole authoring call 3.708 s) |
| Prompt hash (system ␀ user) | `d696b085877558e71dc4ad8abc3e0b6b59da41b2b978c6c93c6244d0be4f8bba` |
| Generated program hash (sha256) | `ea65fe0b0fb7d5ba88f8ff6385e0a202e358f12790fb9df59e16cddadb79d819` (2 443 bytes, 61 lines) |
| Static gates | **passed**: AST whitelist + capability registry + shape gate (branch, loop, retry, state, multi-capability, raise) |
| Offline execution | **COMPLETED** twice — clean run, and a run with an injected failed grasp that the program retried |
| Unit tests | **37 passed** (new file); whole agent package **179 passed**, no regression |
| Template fallback | **none** — `author.py` (the baseline) is byte-identical, untouched |

---

## 1. What this round adds, and the rules it keeps

Adds the missing layer between "a task in natural language" and "a program the
runtime will accept": a *real* model call whose output is **checked** before it
is allowed to be called a program, with provenance that can be audited later.

Boundaries that were deliberately not moved:

* no new architecture: the author is a peer of `flexcell_agent.author`, not a
  replacement; the template baseline is untouched and still the explicit choice
  of a caller (`author.author_task(mode='template')`);
* `sandbox.py` / `runtime.py` / `broker.py` / `capabilities.py` / the safety
  layer are unchanged — the author only *calls* their gates;
* nothing was executed against the robot; the stack was not started or stopped;
* no git commit, no threshold change, no fabricated numbers (every number in
  this document is copied from an artifact or a provider/ledger response).

---

## 2. Files

| Path | Role |
| --- | --- |
| `src/flexcell/flexcell_agent/llm_author.py` (1 937 lines) | the author: prompt builder, transport seam, ledger seam, extraction, gates, provenance, typed errors |
| `src/flexcell/flexcell_agent/test/test_llm_author.py` (573 lines) | 37 offline tests (fake transport + fake ledger) |
| `scripts/llm_author/probe_endpoint.py` | one 8-token real call to prove credential/network/ledger before the expensive one |
| `scripts/llm_author/run_real_authoring.py` | the acceptance run: real authoring + artifacts |
| `scripts/llm_author/verify_program_offline.py` | executes the authored program on the offline fake broker, with and without an injected grasp failure |
| `scripts/llm_author/verify_evidence.py` | recomputes every hash/number in the evidence; exits non-zero on any mismatch |
| `scripts/llm_author/artifacts/last_run.json` | full provenance (prompt, raw answer, attempts, usage, cost, ledger) |
| `scripts/llm_author/artifacts/last_program.py` | the accepted program |
| `scripts/llm_author/artifacts/last_prompt.md` | the exact prompt bytes sent |
| `scripts/llm_author/artifacts/offline_run.json` | the two offline executions |

---

## 3. Design

### 3.1 API

```python
class LLMProgramAuthor:
    def __init__(self, *, endpoint=None, model=None, api_key_file=None,
                 budget_file=None, budget=None, transport=None,
                 timeout_s=None, max_tokens=None, temperature=0.1,
                 max_attempts=3, retry_sleep_s=0.0, thinking=None,
                 include_thinking=None, reasoning_effort=None,
                 catalog=None, include_prompt=True, require_shape=False,
                 env=None): ...

    def author(self, task_text, world=None, *, spec=None, catalog=None) -> AuthoredProgram
    def author_result(self, task_text, world=None, *, spec=None, catalog=None) -> AuthorResult
```

* `author()` returns `AuthoredProgram(program: ProgramSource, provenance: Provenance)`.
  `ProgramSource` is the repo's `str` subclass, so the program goes straight into
  `run_program()`; it is tagged `author='llm'`.
* `author()` **raises** a typed `LLMAuthorError` on failure (so a driver can
  branch on the code).
* `author_result()` **never raises for an authoring failure**: it returns
  `AuthorResult(author='llm_failed', ok=False, program=None, error={...}, provenance=...)`.
  `result.source` is `''` in that case — there is no program text to mistake for
  a generated one.
* `transport` and `budget` are injectable, which is how the tests exercise every
  failure path without a socket.

### 3.2 What the prompt must contain — and where each part comes from

The prompt is assembled, not hand-written, so it cannot drift away from the gate:

| Prompt section | Source of truth |
| --- | --- |
| Language subset (allowed statements, forbidden constructs, forbidden names, allowed builtins/attributes, `raise` allow-list, size/nesting limits) | read **from `flexcell_agent.sandbox`** (`ALLOWED_BUILTIN_CALLS`, `ALLOWED_ATTRIBUTES`, `FORBIDDEN_NAMES`, `ALLOWED_RAISE`, `MAX_SOURCE_BYTES`, `MAX_FUNCTION_NESTING`, `MAX_LAMBDA_ARGS`) |
| Capability registry (name, action, safety class, timeout, pre/postconditions, per-parameter kind/required/default/min/max/choices/unit/description) | `flexcell_agent.capabilities.CATALOG` + `ParamSpec` |
| Runtime API (`ctx.call/observe/log/now/iters/state`, `Result` fields, world-view shape, call/loop accounting) | `worker.py` (what actually exists inside the child) |
| Safety constraints (freshness, object known/available, workspace box, `deadline_ms` 0 or [500, 60000], sim-only, motion rate limit; a REJECT moved nothing) | contract 3.2 summary (the safety layer remains the authority) |
| The deliverable: a real controller — branch on state, bounded loop, re-observe before retry, state, multi-capability, `raise` on exhaustion, **raw source only** | task requirement 2 of this round |

The system prompt is 9 693 characters, the user prompt 2 117 characters; both are
in `last_prompt.md` and their concatenation plus a `\x00` separator hashes to the
recorded `prompt_sha256`.

### 3.3 Three gates, in the runtime's own order

```
model text ─► extract (raw | fenced | JSON-wrapped)
           ─► sandbox.validate()            → LLM_AUTHOR_STATIC_REJECT   (rule + line + snippet)
           ─► capability registry gate      → LLM_AUTHOR_CAPABILITY_REJECT
                 • every ctx.call / ctx.observe is on the receiver ctx (statically visible)
                 • capability name must be a string literal and be in CATALOG
                 • no unknown parameters, no missing required parameters
                 • literal values validated with capabilities.validate_params (range/choices/kind)
           ─► at least one capability call  → LLM_AUTHOR_NO_CAPABILITY_CALL
           ─► shape gate (opt-in)           → LLM_AUTHOR_SHAPE_REJECT
                 features: branch, loop, retry, state, multi_capability, raise_on_exhaustion
```

A rejection carries `rule`, `lineno` and the offending snippet, and the **next
attempt's prompt contains that verdict plus the rejected program** — the repair
loop is a real second model call, not a local patch.

### 3.4 Typed failures (requirement 4)

| Code | When |
| --- | --- |
| `LLM_AUTHOR_CONFIG` | no endpoint/model, unreadable credential, missing ledger file (refuses to *create* a ledger), bad limits, unknown capability in `spec` |
| `LLM_AUTHOR_BUDGET_EXHAUSTED` | the ledger refused the reservation — **no request is sent** |
| `LLM_AUTHOR_BUDGET_SETTLE_REJECTED` | the provider's usage broke the reservation assumptions |
| `LLM_AUTHOR_TRANSPORT_ERROR` | no HTTP answer, non-200, or a provider error envelope (retryable per status) |
| `LLM_AUTHOR_BAD_RESPONSE` | HTTP 200 without choices/content, non-JSON body, `finish_reason=length` |
| `LLM_AUTHOR_STATIC_REJECT` | the AST whitelist refused the program |
| `LLM_AUTHOR_CAPABILITY_REJECT` | unregistered capability / unknown / missing / out-of-range literal parameter |
| `LLM_AUTHOR_NO_CAPABILITY_CALL` | the program never touches the robot |
| `LLM_AUTHOR_SHAPE_REJECT` | requested shape feature missing (`require_shape`) |

Retry policy is part of the honesty story: 4xx (except 408/409/425/429), auth
errors and budget refusal are **not** retried; 5xx/429/timeouts/malformed
answers/static rejections are (with the gate's reason fed back).

### 3.5 Provenance (requirement 3)

Per attempt: model, endpoint, request bytes, prompt sha256, HTTP status, raw
response sha256, response model, provider request id, finish reason, extraction
kind, program text + sha256, prompt/completion/total tokens **as reported**,
cost as settled, budget call id and status, latency, failure code/rule/line/message,
capability list, shape audit.
Per request: task text+sha256, world sha256, catalogue sha256+names, prompt
(sha256 and text), source (sha256, bytes, text), attempt tuple, call count, token
and cost totals **with `tokens_complete`/`cost_complete` flags**, ledger
limit/committed-before, elapsed, and the typed error when failed.

When a response reports no `usage`, the provenance says `null` and
`tokens_complete:false` — it never invents zero.

### 3.6 The invariant that makes `author='llm'` mean something

`author='llm'` is returned **only** after: reservation accepted → HTTP 200 →
message content present → program extracted → AST gate passed → registry gate
passed → shape gate passed (when requested) → ledger settled. There is no code
path that produces `author='llm'` from a template, and no code path that
silently swaps in one. `author.py` (the template baseline) is not imported for
generation at all; only `ProgramSource` is reused.

### 3.7 What it explicitly does not do

Generation is not permission. The module never executes a program, never calls
`SafetyLayer`, and cannot add a robot API. Whatever it emits still has to pass
`run_program()`'s AST gate, the Broker's registry/parameter check and
`SafetyLayer.admit()/verify()`. A program that reaches the robot with a
`ctx.call('pick', ...)` is *proposing* a pick; the broker and the safety layer
decide. The static checks here are a cheap early reject for the model's benefit,
not a security boundary.

---

## 4. The real call (evidence)

Command:

```bash
source ~/.config/flexcell/deepseek_model.sh
cd /home/ros/agentic_workcell_ws && PYTHONPATH=src/flexcell \
  python3 scripts/llm_author/run_real_authoring.py
```

Task (verbatim): ```text
把 target_box_a 放入 zone_1，若抓取失败就重新观测再重试；最多尝试 3 次，全部失败就报错
```

World: a **FakeWorld snapshot from `flexcell_agent.broker` (offline fixture, not a
live robot observation)** — recorded as such in the artifact, sha256
`6a66634ae13d6139b56cf8dbb84ff869ea93247deccc29841e16701f99889a90`, 759 chars.

| Field | Value |
| --- | --- |
| `author` / `ok` | `llm` / `true` |
| `calls` | 1 |
| `prompt_tokens` / `completion_tokens` / `total_tokens` | 3553 / 647 / 4200 |
| `cost_microyuan` / `cost_cny` | 12 282 / 0.012282 |
| `prompt_sha256` | `d696b085877558e71dc4ad8abc3e0b6b59da41b2b978c6c93c6244d0be4f8bba` |
| `catalog_sha256` (5 capabilities) | `1f497a842f12de3299455816ec11974d1941e9330763aa432a992aafac359ce1` |
| `source_sha256` / bytes | `ea65fe0b0fb7d5ba88f8ff6385e0a202e358f12790fb9df59e16cddadb79d819` / 2 443 |
| `response_extraction` | `raw` (the model returned bare source, as asked) |
| request bytes / attempts | 13 331 / 1 |
| ledger before → after | 598 400 → 610 682 (+12 282 = exactly the settled cost) |
| validation stats | 61 lines, 528 nodes, 1 loop, 0 functions, 17 calls |
| shape | branch ✔ loop ✔ retry ✔ state ✔ multi_capability ✔ raise_on_exhaustion ✔ |

A separate 8-token probe (`probe_endpoint.py`) ran first: HTTP 200, 19 + 1
tokens, 0.000046 CNY, request id `a66478a6-4c5b-4eba-8865-08402130bd85` — it
proves credential/network/ledger before the real request, and is charged to the
same ledger.

---

## 5. The generated program (verbatim, `author='llm'`)

```python
target = "target_box_a"
zone = "zone_1"
max_attempts = 3
ctx.state["attempts"] = []
ctx.state["last_error"] = "none"
ctx.state["phase"] = "start"
done = False

for attempt in range(max_attempts):
    ctx.state["phase"] = "observe"
    obs = ctx.observe()
    if obs is None:
        ctx.state["last_error"] = "observe_none"
        ctx.state["attempts"].append({"attempt": attempt, "error": "observe_none"})
        continue
    objects = obs.get("objects", {})
    carry = obs.get("carry_object", None)
    if carry == target:
        ctx.state["phase"] = "carrying"
    obj = objects.get(target, None)
    if obj is None:
        ctx.state["last_error"] = "object_unknown"
        ctx.state["attempts"].append({"attempt": attempt, "error": "object_unknown"})
        continue
    if not obj.get("available", False) and carry != target:
        ctx.state["last_error"] = "object_unavailable"
        ctx.state["attempts"].append({"attempt": attempt, "error": "object_unavailable"})
        continue

    if carry != target:
        ctx.state["phase"] = "pick"
        pick_res = ctx.call("pick", object_name=target, deadline_ms=0)
        if not pick_res.ok:
            ctx.state["last_error"] = pick_res.error_name
            ctx.state["attempts"].append({"attempt": attempt, "error": pick_res.error_name, "step": "pick"})
            continue
        if not pick_res.verified:
            ctx.state["last_error"] = "pick_unverified"
            ctx.state["attempts"].append({"attempt": attempt, "error": "pick_unverified", "step": "pick"})
            continue

    ctx.state["phase"] = "place"
    place_res = ctx.call("place", object_name=target, zone=zone, deadline_ms=0)
    if not place_res.ok:
        ctx.state["last_error"] = place_res.error_name
        ctx.state["attempts"].append({"attempt": attempt, "error": place_res.error_name, "step": "place"})
        continue

    ctx.state["phase"] = "verify"
    ver_res = ctx.call("verify_at", object_name=target, zone=zone)
    if ver_res.ok and ver_res.verified:
        ctx.state["phase"] = "done"
        ctx.state["last_error"] = "none"
        done = True
        break
    ctx.state["last_error"] = ver_res.error_name
    ctx.state["attempts"].append({"attempt": attempt, "error": ver_res.error_name, "step": "verify"})

if not done:
    ctx.state["phase"] = "failed"
    raise RuntimeError(f"task failed after {max_attempts} attempts, last error: {ctx.state['last_error']}")
```

Why this is a controller and not a template: it is 61 lines the template never
contains — a bounded `for` with per-attempt `continue` paths for five distinct
failure kinds (no observation, object unknown, object unavailable, unverified
pick, failed place, failed verification), a `carry_object` query that avoids a
second pick when already carrying, an explicit `ctx.state` phase machine and
attempt journal, and a `raise` that names the last error. It also differs
structurally from all four template kinds in `author.py` (which use `while` with a
counter, no `carry_object` handling and no per-attempt error journal).

---

## 6. Offline execution (fake backend, no ROS, no simulator)

`verify_program_offline.py` runs the authored program on the repo's offline
harness (`FakeWorld` + `FakeBackend` + `FakeSafety` + `Broker`), i.e. the same
objects the unit tests use. Two scenarios:

| Scenario | Outcome | Capability calls in order | Notes |
| --- | --- | --- | --- |
| A. clean run | `COMPLETED` | observe, pick, place, verify_at | 13 trace events, all postconditions verified |
| B. first grasp fails (`grasp_fail`) | `COMPLETED` | observe, **pick → FAILED ERR_GRASP_FAILED**, observe, pick, place, verify_at | 20 trace events; `ctx.state['attempts']` holds the one failure; retry happened on attempt 2 |

Scenario B is the requirement's own scenario: *"若抓取失败重新观测再试"*. The
program re-observed (a second `observe` before the second `pick`) and then
completed; it did not blind-retry the motion, and it did not report success from
the failed call.

---

## 7. Tests (requirement 6)

```bash
PYTHONPATH=src/flexcell python3 -m pytest \
  src/flexcell/flexcell_agent/test/test_llm_author.py -q
```

```text
.....................................                                    [100%]
37 passed in 0.35s
```

Whole package, no regression:

```text
........................................................................ [ 40%]
........................................................................ [ 80%]
...................................                                      [100%]
179 passed in 3.74s
```

(142 before this round + 37 new.)

Coverage of the required cases — all offline, all with an injected transport and
an in-memory ledger:

| Requirement | Test |
| --- | --- |
| success with real usage numbers | `test_success_records_usage_hashes_and_cost` (also checks prompt/source/catalogue hashes recompute) |
| error code (500 then success; 401 no retry) | `test_http_500_then_success_is_a_retry_with_evidence_of_both`, `test_auth_failure_is_not_retried` |
| budget refusal | `test_budget_refusal_sends_no_request_and_is_typed` (asserts `transport.calls == []`) |
| static rejection | `test_static_reject_exhausts_attempts_and_feeds_the_reason_back` (asserts the gate's sentence appears in the next prompt) |
| unknown capability | `test_unknown_capability_from_the_model_is_a_capability_reject` + 6 parametrised registry-gate cases |
| empty program | `test_empty_program_is_a_static_reject` (`rule == 'empty-program'`) |
| JSON-wrapped program | `test_extraction_accepts_every_shape_a_chat_model_produces` (7 shapes) + `test_json_wrapped_answer_is_accepted_end_to_end` |
| no silent template | `test_llm_failed_result_never_contains_a_program` |
| no network in tests | `test_no_test_can_reach_the_network` (monkeypatches `urllib.request.urlopen` to raise) |
| the program really runs | `test_the_validated_program_runs_through_the_runtime`, `test_the_retry_branch_really_retries_after_a_failed_grasp` |
| no invented tokens | `test_missing_usage_is_reported_as_null_not_zero` |
| truncation is a failure | `test_truncated_answer_is_a_bad_response` (`finish_reason=length`) |
| settle failure is typed | `test_settle_failure_is_typed_and_does_not_claim_success` |
| config is loud | `test_configuration_errors_are_loud`, `test_endpoint_normalisation` |

---

## 8. Evidence self-check (`verify_evidence.py`)

Recomputes, from the artifacts and the repo's own gate (no network, no ROS):

```text
all_ok: true
  last_program.py matches source_sha256            ok
  source_bytes matches                             ok
  prompt_sha256 recomputes from system+user        ok
  catalog_sha256 recomputes from catalog_names     ok
  total tokens == sum of attempts                  ok
  cost == sum of settled attempts                  ok   (12282)
  ledger delta == settled cost                     ok   (598400 -> 610682)
  ledger stayed under its limit                    ok   (610682 / 5000000)
  program still passes the AST + registry + shape gates   ok
  author is llm (no template fallback)             ok
```

---

## 9. Honest limitations

1. **One real generation.** This is a single successful sample at
   `temperature=0.1`; it proves the pipeline works end to end, not a success
   *rate*. Any rate claim needs N independent runs (and budget); that is a
   follow-up, not a conclusion of this document.
2. **The world was a fixture.** The prompt's world came from the offline
   `FakeWorld`, not live perception — labelled as such in the artifact. The
   program only needs object/zone *names*, which the layout supplies.
3. **The offline run is a fake backend.** "COMPLETED" here means the runtime and
   the broker accepted every call and the fake safety verified every
   postcondition; it does not mean the physical grasp succeeds.
4. **Cost is an upper bound.** The ledger books published peak/uncached prices
   and keeps the whole reservation when an outcome is unknown; it is a ceiling,
   not an invoice.
5. **The shape gate is a requirement, not a proof of quality.** It forces
   condition/loop/retry/state/multi-capability/raise; it cannot judge whether the
   retry policy is the *right* one for the task.
6. **Not an isolation boundary.** `llm_author` is a static early-reject layer;
   `runtime.py`/`worker.py` remain the isolation and `SafetyLayer` remains the
   authority.

---

## 10. Reproduce

```bash
cd /home/ros/agentic_workcell_ws
export PYTHONPATH=src/flexcell
source ~/.config/flexcell/deepseek_model.sh      # authorized endpoint + ledger

python3 -m pytest src/flexcell/flexcell_agent/test/test_llm_author.py -q
python3 scripts/llm_author/probe_endpoint.py         # ~20 tokens
python3 scripts/llm_author/run_real_authoring.py     # one authoring call
python3 scripts/llm_author/verify_program_offline.py # offline execution
python3 scripts/llm_author/verify_evidence.py        # recompute every hash
```

The template baseline is still one flag away and unchanged:

```python
from flexcell_agent.author import author_task        # mode='template' default
from flexcell_agent.llm_author import author_program # real model, or llm_failed
```

---

## 11. What a paired experiment can use

* the same task text can be authored by `mode='template'` and by `LLMProgramAuthor`
  and both programs run through `run_program()` with the same broker, the same
  `RunLimits` and the same safety layer — the pairing is available without any
  further code;
* every run is traceable to a model, a prompt hash, a program hash and a settled
  cost, so "which author produced this trace" is answered by evidence, not by a
  label a script chose;
* when the model or the endpoint is unavailable the record says
  `author='llm_failed'` with the reason — such a run can be excluded from a
  comparison, but can never be silently counted as a model success.
