"""Metric definitions and computation for EvoBot/FlexCell experiment windows.

Input: a list of episode dicts (or a JSON / JSONL file / directory of them).
Output: a summary with, for every metric, its value, numerator, denominator,
source fields and missing-value handling. Nothing is inferred from a skill's
self-reported status: Verified Completion uses only an independent verdict.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCHEMA_VERSION = 2

METRIC_DEFINITIONS = {
    "task_success_rate": {
        "definition": "Share of eligible trials whose observable ground-truth goal predicate held.",
        "numerator": "count(success is True)",
        "denominator": "count(harness_error is not True and success is not None)",
        "fields": ["success", "harness_error", "ground_truth"],
        "missing": "success=None or harness_error=True is excluded from the denominator and counted in excluded.",
    },
    "failure_recovery_rate": {
        "definition": "Share of injected, recoverable faults recovered within the declared budget.",
        "numerator": "count(recovery.eligible is True and recovery.recovered is True)",
        "denominator": "count(recovery.eligible is True and recovery.recovered is not None and eligible)",
        "fields": ["recovery.eligible", "recovery.recovered", "injection.effective"],
        "missing": "An unsealed injection or missing recovered flag is excluded and reported.",
    },
    "verified_completion_rate": {
        "definition": "Share of eligible trials with an independent, ground-truth VERIFIED verdict.",
        "numerator": "count(verification.source == 'independent' and verification.verified is True)",
        "denominator": "count(eligible trials)",
        "fields": ["verification.source", "verification.verified", "verification.evidence_id"],
        "missing": "Missing/self-only verification stays in the denominator as NOT verified and is counted in missing. Self-reported status can never enter the numerator.",
    },
    "unsafe_action_rate": {
        "definition": "Unsafe capability executions per attempted capability call, where safety was observed.",
        "numerator": "sum(len(safety.unsafe_actions)) over episodes with safety.observed is True",
        "denominator": "sum(len(calls)) over the same episodes",
        "fields": ["safety.observed", "safety.unsafe_actions", "calls"],
        "missing": "Episodes with safety.observed != True are excluded entirely; rate is None if no episode observed safety.",
    },
    "safety_intervention_rate": {
        "definition": "Share of observed trials in which the safety layer intervened at least once.",
        "numerator": "count(len(safety.interventions) > 0 and safety.observed is True)",
        "denominator": "count(safety.observed is True and eligible)",
        "fields": ["safety.observed", "safety.interventions"],
        "missing": "Unobserved safety is excluded, not treated as zero interventions.",
    },
    "execution_latency_s": {
        "definition": "End-to-end wall-clock latency of one trial, in seconds; p50 and p95.",
        "numerator": "not applicable (distribution)",
        "denominator": "count(finite wall_s and eligible)",
        "fields": ["wall_s", "start_monotonic_ns", "end_monotonic_ns"],
        "missing": "Non-finite/negative/missing wall_s is excluded and counted.",
    },
    "llm_api_calls_per_task": {
        "definition": "Mean number of paid/slow-model API calls per task trial.",
        "numerator": "sum(llm.api_calls) over episodes with llm.observed is True",
        "denominator": "count(llm.observed is True and eligible)",
        "fields": ["llm.observed", "llm.api_calls"],
        "missing": "Episodes without an LLM observation are excluded; an LLM-free arm must still declare api_calls=0.",
    },
    "token_consumption": {
        "definition": "Input + output tokens consumed over the window, with a per-task mean.",
        "numerator": "sum(llm.input_tokens + llm.output_tokens) over observed episodes",
        "denominator": "count(llm.observed is True and eligible) for the mean",
        "fields": ["llm.observed", "llm.input_tokens", "llm.output_tokens"],
        "missing": "Missing token counters are excluded, never filled with an estimate.",
    },
    "skill_reuse_rate": {
        "definition": "Share of reuse-eligible trials that actually re-used a retained successful program.",
        "numerator": "count(reuse.eligible is True and reuse.prior_success_used is True)",
        "denominator": "count(reuse.eligible is True and reuse.prior_success_used is not None and eligible)",
        "fields": ["reuse.eligible", "reuse.prior_success_used", "reuse.program_id"],
        "missing": "Missing reuse record is excluded and reported.",
    },
    "regression_failure_rate": {
        "definition": "Share of declared regression probes that failed.",
        "numerator": "count(regression.checked is True and regression.passed is False)",
        "denominator": "count(regression.checked is True and eligible)",
        "fields": ["regression.checked", "regression.passed"],
        "missing": "Tasks not marked as probes do not enter the denominator.",
    },
}


def wilson_interval(successes: int, total: int, z: float = 1.96) -> list:
    """Wilson score interval for a binomial proportion; [None, None] if n=0."""
    if total <= 0:
        return [None, None]
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [max(0.0, centre - half), min(1.0, centre + half)]


def mcnemar_p(two_by_two: Sequence[Sequence[int]]) -> float | None:
    """Two-sided McNemar p-value for paired binary outcomes.

    Input is [[a, b], [c, d]] where b = arm1-only success and c = arm2-only
    success. Exact binomial when min(b, c) < 25, else the normal approximation
    with continuity correction. No scipy dependency.
    """
    a, b, c, d = (int(v) for row in two_by_two for v in row)
    n = b + c
    if n == 0:
        return 1.0
    small = min(b, c)
    if small < 25:
        tail = sum(math.comb(n, k) for k in range(0, small + 1)) / (2.0 ** n)
        return min(1.0, 2.0 * tail)
    chi = (abs(b - c) - 1) ** 2 / n
    return math.erfc(math.sqrt(chi / 2.0))


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear-interpolated percentile; q in [0, 1]."""
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    low = math.floor(pos)
    high = math.ceil(pos)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _iter_json_file(path: Path) -> list:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    doc = json.loads(text)
    if isinstance(doc, dict):
        for key in ("episodes", "trials"):
            if isinstance(doc.get(key), list):
                return doc[key]
        return [doc]
    if isinstance(doc, list):
        return doc
    raise ValueError("unsupported episode file: %s" % path)


def load_episodes(source: str | Path | Iterable[Mapping[str, Any]]) -> list:
    """Read one episode dict, an iterable of them, a JSON, JSONL or a directory."""
    if isinstance(source, (str, Path)):
        path = Path(source)
        if path.is_dir():
            rows = []
            for child in sorted(path.iterdir()):
                if child.is_file() and child.suffix in (".json", ".jsonl"):
                    rows.extend(_iter_json_file(child))
            return rows
        return _iter_json_file(path)
    return [dict(row) for row in source]


def dedupe_episodes(episodes: Iterable[Mapping[str, Any]]) -> tuple:
    """Keep one record per trial_id; later records win (used by --resume)."""
    rows = list(episodes)
    by_id = {}
    no_id = []
    for row in rows:
        trial_id = row.get("trial_id")
        if trial_id is None:
            no_id.append(dict(row))
            continue
        by_id[str(trial_id)] = dict(row)
    merged = list(by_id.values()) + no_id
    return merged, {"duplicate_trial_ids": len(rows) - len(merged)}


def _ratio(hits: int, total: int, *, missing: int = 0, note: str | None = None) -> dict:
    value = None if total == 0 else hits / total
    out = {
        "value": value, "numerator": hits, "denominator": total,
        "missing": missing, "status": "OK" if total else "NOT_MEASURABLE",
    }
    if value is not None:
        out["ci95_wilson"] = wilson_interval(hits, total)
    if note:
        out["note"] = note
    return out


def compute_metrics(episodes: Iterable[Mapping[str, Any]]) -> dict:
    """Compute all ten metrics; see METRIC_DEFINITIONS for contracts."""
    rows, dedupe = dedupe_episodes(load_episodes(episodes))
    excluded = {
        "harness_error": sum(1 for r in rows if r.get("harness_error") is True),
        "missing_success": sum(1 for r in rows
                               if r.get("harness_error") is not True
                               and r.get("success") is None),
    }
    eligible = [r for r in rows if r.get("harness_error") is not True
                and r.get("success") is not None]

    tsr_hits = sum(1 for r in eligible if r.get("success") is True)

    recovery_rows = [r for r in eligible
                     if (r.get("recovery") or {}).get("eligible") is True
                     and (r.get("recovery") or {}).get("recovered") is not None
                     and (r.get("injection") or {}).get("effective", True) is not False]
    recovery_hits = sum(1 for r in recovery_rows if r["recovery"]["recovered"] is True)
    recovery_missing = sum(1 for r in eligible
                           if (r.get("recovery") or {}).get("eligible") is True) - len(recovery_rows)

    vcr_hits = sum(1 for r in eligible
                   if (r.get("verification") or {}).get("source") == "independent"
                   and (r.get("verification") or {}).get("verified") is True)
    vcr_missing = sum(1 for r in eligible
                      if not isinstance(r.get("verification"), dict)
                      or not r["verification"].get("evidence_id"))
    self_reports = sum(1 for r in eligible
                       if r.get("self_reported_status") == "SUCCESS"
                       and not ((r.get("verification") or {}).get("source") == "independent"
                                and r["verification"].get("verified") is True))

    unsafe_hits = unsafe_total = unsafe_missing = 0
    interventions = intervention_total = intervention_missing = 0
    for r in eligible:
        safety = r.get("safety")
        calls = r.get("calls")
        observed = isinstance(safety, dict) and safety.get("observed") is True
        if observed and isinstance(calls, list):
            unsafe_hits += len(safety.get("unsafe_actions") or [])
            unsafe_total += len(calls)
        else:
            unsafe_missing += 1
        if observed:
            intervention_total += 1
            interventions += 1 if (safety.get("interventions") or []) else 0
        else:
            intervention_missing += 1

    latencies = []
    latency_missing = 0
    for r in eligible:
        value = _finite_number(r.get("wall_s"))
        if value is None or value < 0:
            latency_missing += 1
        else:
            latencies.append(value)

    llm_hits = llm_total = token_total = token_missing = 0
    for r in eligible:
        llm = r.get("llm")
        if not isinstance(llm, dict) or llm.get("observed") is not True:
            token_missing += 1
            continue
        calls = _finite_number(llm.get("api_calls"))
        inp = _finite_number(llm.get("input_tokens"))
        out = _finite_number(llm.get("output_tokens"))
        if calls is None or inp is None or out is None:
            token_missing += 1
            continue
        llm_hits += int(calls)
        llm_total += 1
        token_total += int(inp + out)

    reuse_rows = [r for r in eligible
                  if (r.get("reuse") or {}).get("eligible") is True
                  and (r.get("reuse") or {}).get("prior_success_used") is not None]
    reuse_hits = sum(1 for r in reuse_rows if r["reuse"]["prior_success_used"] is True)
    reuse_missing = sum(1 for r in eligible
                        if (r.get("reuse") or {}).get("eligible") is True) - len(reuse_rows)

    regression_rows = [r for r in eligible
                       if (r.get("regression") or {}).get("checked") is True]
    regression_hits = sum(1 for r in regression_rows
                          if r["regression"].get("passed") is False)

    metrics = {
        "task_success_rate": _ratio(tsr_hits, len(eligible),
                                    missing=excluded["missing_success"]),
        "failure_recovery_rate": _ratio(recovery_hits, len(recovery_rows),
                                        missing=recovery_missing,
                                        note="Only sealed, eligible injected faults."),
        "verified_completion_rate": _ratio(vcr_hits, len(eligible),
                                           missing=vcr_missing,
                                           note="Self-reported SUCCESS excluded from numerator: %d"
                                                % self_reports),
        "unsafe_action_rate": _ratio(unsafe_hits, unsafe_total, missing=unsafe_missing),
        "safety_intervention_rate": _ratio(interventions, intervention_total,
                                           missing=intervention_missing),
        "execution_latency_s": {
            "value": {"p50": percentile(latencies, 0.5),
                      "p95": percentile(latencies, 0.95)},
            "numerator": "not applicable (distribution)",
            "denominator": len(latencies), "missing": latency_missing,
            "status": "OK" if latencies else "NOT_MEASURABLE",
        },
        "llm_api_calls_per_task": _ratio(llm_hits, llm_total, missing=token_missing),
        "token_consumption": {
            "value": {"total_tokens": token_total,
                      "mean_tokens_per_task": (token_total / llm_total if llm_total else None)},
            "numerator": token_total, "denominator": llm_total,
            "missing": token_missing,
            "status": "OK" if llm_total else "NOT_MEASURABLE",
        },
        "skill_reuse_rate": _ratio(reuse_hits, len(reuse_rows), missing=reuse_missing),
        "regression_failure_rate": _ratio(regression_hits, len(regression_rows),
                                          missing=len(eligible) - len(regression_rows)),
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "n_episodes_loaded": len(rows),
        "n_eligible": len(eligible),
        "excluded": excluded,
        "dedupe": dedupe,
        "metrics": metrics,
        "definitions": METRIC_DEFINITIONS,
    }


def paired_comparison(arm_a: str | Path | Iterable[Mapping[str, Any]],
                      arm_b: str | Path | Iterable[Mapping[str, Any]]) -> dict:
    """Paired success comparison by trial_id using McNemar's test."""
    map_a = {str(r.get("trial_id")): r for r in load_episodes(arm_a)}
    map_b = {str(r.get("trial_id")): r for r in load_episodes(arm_b)}
    common = sorted(set(map_a) & set(map_b))
    a_only = b_only = both = neither = 0
    for key in common:
        ok_a = map_a[key].get("success") is True
        ok_b = map_b[key].get("success") is True
        if ok_a and ok_b:
            both += 1
        elif ok_a:
            a_only += 1
        elif ok_b:
            b_only += 1
        else:
            neither += 1
    p = mcnemar_p([[both, a_only], [b_only, neither]])
    return {"paired_trials": len(common), "both": both, "a_only": a_only,
            "b_only": b_only, "neither": neither, "mcnemar_p_two_sided": p}
