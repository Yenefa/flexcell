#!/usr/bin/env python3
"""Build artifacts/round2/FINAL_SUMMARY.json + the markdown data rows for the doc.

Reads only artifacts on disk (rows.jsonl, episode_*.json, trial.json).  No
conclusions: every field is either counted from evidence or explicitly null.
"""
from __future__ import annotations
import collections, json, statistics, sys
from pathlib import Path

TAG_RANK = {"main": 0, "rerun": 1, "rerun2": 2}


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def rows_of(window: Path):
    rows = []
    path = window / "rows.jsonl"
    if not path.exists():
        return rows
    for index, line in enumerate(path.read_text().splitlines()):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        row["_order"] = index
        rows.append(row)
    return rows


def pick_latest(rows):
    """One row per (pair_id, arm): highest tag rank wins, then the later row."""
    best = {}
    for row in rows:
        key = (row.get("pair_id"), row.get("arm"))
        rank = (TAG_RANK.get(str(row.get("tag") or "main"), 0), row["_order"])
        if key not in best or rank > best[key][0]:
            best[key] = (rank, row)
    return {key: value[1] for key, value in best.items()}


def episodes(window: Path):
    out = []
    for path in sorted(window.rglob("episode_*.json")):
        payload = read_json(path, {})
        if isinstance(payload, dict):
            payload["_path"] = str(path)
            out.append(payload)
    return out


def main(argv):
    window = Path(argv[1] if len(argv) > 1 else "artifacts/round2/W_R2WIN2")
    out_path = Path(argv[2] if len(argv) > 2 else "artifacts/round2/FINAL_SUMMARY.json")
    rows = rows_of(window)
    latest = pick_latest(rows)
    cells = collections.defaultdict(list)
    for (pair, arm), row in latest.items():
        cells[(row["task_id"], row["arm"])].append(row)

    def stats(rs):
        n = len(rs)
        invalid = [r for r in rs if r.get("preflight") not in (None, "VALID")
                   or r.get("success_basis") == "INVALID_INFRA"
                   or "invalid_infra" in (r.get("flags") or [])]
        express = [r for r in rs if r.get("success_basis") == "NOT_EXPRESSIBLE"]
        valid = [r for r in rs if r not in invalid and r not in express]
        succ = [r for r in valid if r.get("success")]
        selfrep = [r for r in valid if r.get("self_reported_success")]
        indep = [r for r in valid if r.get("independent_success")]
        ver_self = [r for r in selfrep if r.get("independent_success")]
        errors = [r["horizontal_error_m"] * 1000.0 for r in valid
                  if isinstance(r.get("horizontal_error_m"), (int, float))]
        return {
            "n": n, "n_valid": len(valid), "counted_in_denominator": len(valid),
            "success": len(succ), "invalid_infra": len(invalid),
            "expressibility": len(express),
            "independent_success": len(indep),
            "self_reported_success": len(selfrep),
            "injection_effective": sum(1 for r in valid
                                       if r.get("injection_effective") is True),
            "horizontal_error_mm": {
                "median": round(statistics.median(errors), 3) if errors else None,
                "max": round(max(errors), 3) if errors else None,
            },
            "tsr": round(100.0 * len(succ) / len(valid), 1) if valid else None,
            "vcr": (round(100.0 * len(ver_self) / len(selfrep), 1) if selfrep else None),
            "frr": round(100.0 * len([r for r in valid if r.get("self_reported_success")
                                     and not r.get("independent_success")]) / len(valid), 1)
                   if valid else None,
        }

    cell_list = []
    for key in sorted(cells):
        rs = cells[key]
        s = stats(rs)
        notes = []
        if s["invalid_infra"]:
            notes.append("%d INVALID_INFRA (preflight refused; not a success)"
                         % s["invalid_infra"])
        if s["expressibility"]:
            notes.append("%d expressibility (arm A cannot express; not counted)"
                         % s["expressibility"])
        tags = sorted({str(r.get("tag") or "main") for r in rs})
        if tags != ["main"]:
            notes.append("tags=%s" % ",".join(tags))
        repairs = [r.get("repair_class") for r in rs if r.get("repair_class")]
        if repairs:
            notes.append("repair_class=" + ",".join(sorted(set(map(str, repairs)))))
        cell_list.append({
            "task_id": key[0], "arm": key[1], "n": s["n"], "n_valid": s["n_valid"],
            "counted_in_denominator": s["counted_in_denominator"],
            "success": s["success"], "independent_success": s["independent_success"],
            "self_reported_success": s["self_reported_success"],
            "invalid_infra": s["invalid_infra"],
            "injection_effective": s["injection_effective"],
            "horizontal_error_mm": s["horizontal_error_mm"],
            "tsr": s["tsr"], "vcr": s["vcr"], "frr": s["frr"],
            "note": "; ".join(notes),
        })

    totals = {}
    for arm in ("A", "B", "C"):
        rs = [row for row in latest.values() if row.get("arm") == arm]
        totals[arm] = stats(rs)
    t4 = [c for c in cell_list if c["task_id"] == "T4"]

    eps = episodes(window)
    llm_calls = sum(int(e.get("llm_calls") or 0) for e in eps)
    total_tokens = sum(int(e.get("tokens") or 0) for e in eps)
    prompt_tokens = completion_tokens = 0
    has_prompt_split = False
    model_names = set()
    program_hashes = set()
    for e in eps:
        author = ((e.get("state") or {}).get("author") or {})
        if isinstance(author, dict):
            p = author.get("prompt_tokens") or author.get("input_tokens")
            c = author.get("completion_tokens") or author.get("output_tokens")
            if isinstance(p, int) and isinstance(c, int):
                prompt_tokens += p
                completion_tokens += c
                has_prompt_split = True
            if author.get("model"):
                model_names.add(str(author["model"]))
        if e.get("source_sha256"):
            program_hashes.add(str(e["source_sha256"]))
    window_meta = read_json(window / "window.json", {}) or {}
    summary = {
        "schema_version": 1,
        "window": {
            "id": window_meta.get("window_id") or window.name,
            "path": str(window),
            "seed": 21,
            "trials": 5,
            "real_window": window_meta.get("synthetic") is False,
            "qualification": window_meta.get("qualification"),
            "created_at": window_meta.get("created_at"),
            "finished_at": None,
            "git_commit": (window_meta.get("fingerprint") or {}).get("git_head"),
            "layout_digest": (window_meta.get("fingerprint") or {}).get("layout_digest"),
            "registry_raw_sha256": window_meta.get("registry_raw_sha256"),
            "invocation": "scripts/round2/run_window.sh + resume_window.sh/resume2.sh (serial, one trial at a time)",
        },
        "cells": cell_list,
        "totals": {
            "by_arm": totals,
            "T4_negative_control": {
                c["arm"]: {"success": c["success"], "n": c["n"], "note": c["note"]}
                for c in t4},
        },
        "llm": {
            "calls": llm_calls,
            "prompt_tokens": prompt_tokens if has_prompt_split else None,
            "completion_tokens": completion_tokens if has_prompt_split else None,
            "total_tokens": total_tokens,
            "cost_usd": None,
            "cost_note": "endpoint is configured by the lead (FLEXCELL_LLM_ENDPOINT); per-token pricing is not in the artifacts, so no cost is claimed",
            "model": ",".join(sorted(model_names)) or None,
            "model_source": "per-episode author provenance",
            "program_sha256": sorted(program_hashes),
            "n_programs": len(program_hashes),
        },
        "exclusions": [
            {"path": "artifacts/round2/W_R2WIN1", "reason": "aborted: PYTHONPATH overwritten, arm A could not import rclpy (harness error); 1 B row only; not pooled"},
            {"path": "artifacts/round2/CANARY", "reason": "pipeline canaries t90 (template) / t91 (llm); not pooled"},
            {"path": "artifacts/round2/DRYRUN_*", "reason": "synthetic offline self-checks (FakeBackend), qualification=SYNTHETIC_DRY_RUN_NO_EVIDENCE"},
            {"path": "artifacts/round2/RECOVERY_DRYRUN", "reason": "synthetic recovery-loop self-check"},
            {"path": "artifacts/round2/PLAN_FINAL", "reason": "matrix plan, no trials"},
            {"path": "artifacts/round2/W_R2WIN2 rows with tag=main for T2 B/C", "reason": "chain-author bug (LLM author ignored spec.object/zone -> step 1 did both placements -> step 2 preflight refused); superseded by tag=rerun2 rows, kept for audit"},
        ],
        "limitations": [
            "D1 T2 chain runs in-process with the driver's own functions (driver CLI is one object+zone per process and --no-reset is INVALID); one verified reset, reset_scope=chain_start, both objects preflighted, both zones verified by SafetyLayer.verify.",
            "D1b chain author bug found live: LLMProgramAuthor reads spec['objects'/'object_names'/'zones'/'zone_names'] while the driver sets spec['object'/'zone']; step 1 retargeted to the full chain and step 2's preflight refused it (target_already_satisfied). Fixed by setting both key shapes; T2 B/C re-run with tag=rerun2.",
            "D2 T4 uses a literal observe-only program through the driver's functions (no --source-file in the driver); criteria_source=live_program_run completion rule, program sha256 recorded.",
            "D3 all arms pass SafetyLayer; B/C differ only by the repair loop; G2 ablation left offline (no bypass arm was run).",
            "D4 success criterion is P=0.060 m only; 12 mm is reported as precision_pass and never as success; tolerance_conflict removed.",
            "D5 LLM author is flexcell_agent.llm_author via driver --author llm; author.py mode='llm' was not used.",
            "D6 injection uses round2_lib sealed path (single request id, empty clear payload); scripts/evo/inject.py and runner.py real-A injection were not used.",
            "D7 owner fixes consumed: episode.CallRecord.ok accepts EXECUTED; propose() writes retries as well; round2_recovery still records driver_status_bridge and reports param_repair_inert if it ever fires.",
            "D8 scripts/evo/tasks.json is deprecated for round 2; only round2_tasks.json + layout.json were used.",
            "D9 old /home/ros/evo_out/T1 episode not used as evidence; driver now uses RosBackend(world_ttl_s=0.0).",
            "Arm A enforcement gap: the shipped FSM issues its own pick/place inside the server, so SafetyLayer can only veto before launch and verify afterwards (trial.json.enforcement_gap).",
            "Timezone/clock: all timestamps are local +0800 from the same host.",
        ],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")

    md = ["| task | arm | n | n_valid | success | TSR | VCR | FRR | INVALID_INFRA | inj_eff | err_median_mm | err_max_mm | note |",
          "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for c in cell_list:
        md.append("| %s | %s | %d | %d | %d | %s | %s | %s | %d | %d | %s | %s | %s |" % (
            c["task_id"], c["arm"], c["n"], c["n_valid"], c["success"],
            "n/a" if c["tsr"] is None else "%.0f%%" % c["tsr"],
            "n/a" if c["vcr"] is None else "%.0f%%" % c["vcr"],
            "n/a" if c["frr"] is None else "%.0f%%" % c["frr"],
            c["invalid_infra"], c["injection_effective"],
            c["horizontal_error_mm"]["median"], c["horizontal_error_mm"]["max"],
            c["note"] or "-"))
    md.append("")
    md.append("LLM: calls=%d total_tokens=%d programs=%d" % (llm_calls, total_tokens, len(program_hashes)))
    (window / "cells_table.md").write_text("\n".join(md) + "\n")
    print(json.dumps({"out": str(out_path), "cells": len(cell_list),
                      "llm_calls": llm_calls, "tokens": total_tokens}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
