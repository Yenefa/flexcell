#!/usr/bin/env python3
"""FINAL_SUMMARY_R3: merge W_R2WIN2 + W_R2WIN3 (T2 rerun3) + ABL_R2 ablation.

Reads artifacts only. Never overwrites FINAL_SUMMARY.json (round-2 window).
Tag priority per (pair_id, arm): main < rerun < rerun2 < rerun3 (later tag wins).
"""
from __future__ import annotations

import collections
import json
import statistics
import sys
from pathlib import Path

TAG_RANK = {"main": 0, "rerun": 1, "rerun2": 2, "rerun3": 3}
WINDOWS = [("W_R2WIN2", 0), ("W_R2WIN3", 1)]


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
        row["_window"] = window.name
        rows.append(row)
    return rows


def merge_rows(artifacts: Path):
    best = {}
    for name, window_rank in WINDOWS:
        for row in rows_of(artifacts / name):
            key = (row.get("pair_id"), row.get("arm"))
            rank = (TAG_RANK.get(str(row.get("tag") or "main"), 0), window_rank, row["_order"])
            if key not in best or rank > best[key][0]:
                best[key] = (rank, row)
    return {key: value[1] for key, value in best.items()}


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
        "expressibility": len(express), "independent_success": len(indep),
        "self_reported_success": len(selfrep),
        "injection_effective": sum(1 for r in valid
                                   if r.get("injection_effective") is True),
        "horizontal_error_mm": {
            "median": round(statistics.median(errors), 3) if errors else None,
            "max": round(max(errors), 3) if errors else None},
        "tsr": round(100.0 * len(succ) / len(valid), 1) if valid else None,
        "vcr": round(100.0 * len(ver_self) / len(selfrep), 1) if selfrep else None,
        "frr": (round(100.0 * len([r for r in valid if r.get("self_reported_success")
                                  and not r.get("independent_success")]) / len(valid), 1)
                if valid else None),
    }


def episodes(*roots):
    out = []
    for root in roots:
        if not Path(root).exists():
            continue
        for path in sorted(Path(root).rglob("episode_*.json")):
            payload = read_json(path, {})
            if isinstance(payload, dict):
                out.append(payload)
    return out


def main(argv):
    artifacts = Path(argv[1] if len(argv) > 1 else "artifacts/round2")
    out_path = Path(argv[2] if len(argv) > 2 else artifacts / "FINAL_SUMMARY_R3.json")
    latest = merge_rows(artifacts)
    cells = collections.defaultdict(list)
    for (pair, arm), row in latest.items():
        cells[(row["task_id"], row["arm"])].append(row)
    cell_list = []
    for key in sorted(cells):
        rs = cells[key]
        s = stats(rs)
        notes = []
        if s["invalid_infra"]:
            notes.append("%d INVALID_INFRA (preflight refused; not a success)" % s["invalid_infra"])
        if s["expressibility"]:
            notes.append("%d expressibility (not counted)" % s["expressibility"])
        tags = sorted({str(r.get("tag") or "main") for r in rs})
        if tags != ["main"]:
            notes.append("tags=" + ",".join(tags))
        repairs = [r.get("repair_class") for r in rs if r.get("repair_class")]
        if repairs:
            notes.append("repair_class=" + ",".join(sorted(set(map(str, repairs)))))
        wins = sorted({r.get("_window") for r in rs})
        cell_list.append(dict(task_id=key[0], arm=key[1], **s,
                              windows=wins, note="; ".join(notes)))
    totals = {}
    for arm in ("A", "B", "C"):
        rs = [row for row in latest.values() if row.get("arm") == arm]
        totals[arm] = stats(rs)
    eps = episodes(artifacts / "W_R2WIN2", artifacts / "W_R2WIN3", artifacts / "ABL_R2")
    llm_calls = sum(int(e.get("llm_calls") or 0) for e in eps)
    tokens = sum(int(e.get("tokens") or 0) for e in eps)
    prompt = completion = 0
    split = False
    models = set()
    programs = set()
    for e in eps:
        author = (e.get("state") or {}).get("author") or {}
        if isinstance(author, dict):
            p = author.get("prompt_tokens") or author.get("input_tokens")
            c = author.get("completion_tokens") or author.get("output_tokens")
            if isinstance(p, int) and isinstance(c, int):
                prompt += p
                completion += c
                split = True
            if author.get("model"):
                models.add(str(author["model"]))
        if e.get("source_sha256"):
            programs.add(str(e["source_sha256"]))
    ablation_dir = artifacts / "ABL_R2"
    ablation = read_json(ablation_dir / "ablation_summary.json", {}) or {}
    summary = {
        "schema_version": 1,
        "windows": [
            {"id": "W_R2WIN2", "role": "round-2 real window (T1/T2-A/T3/T4); T2 B/C superseded",
             "path": str(artifacts / "W_R2WIN2")},
            {"id": "W_R2WIN3", "role": "T2 B/C rerun3 after the chain-preflight fix",
             "path": str(artifacts / "W_R2WIN3")},
        ],
        "window": {
            "id": "W_R2WIN2+W_R2WIN3",
            "seed": 21, "trials": 5, "real_window": True,
            "git_commit": (read_json(artifacts / "W_R2WIN3" / "window.json", {}) or {}).get(
                "fingerprint", {}).get("git_head") if isinstance(
                (read_json(artifacts / "W_R2WIN3" / "window.json", {}) or {}).get("fingerprint"), dict)
                else None,
            "merge_rule": "per (pair_id, arm): highest tag main<rerun<rerun2<rerun3, then later window",
        },
        "cells": cell_list,
        "totals": {"by_arm": totals,
                   "T4_negative_control": {
                       c["arm"]: {"success": c["success"], "n": c["n"], "note": c["note"]}
                       for c in cell_list if c["task_id"] == "T4"}},
        "ablation": {
            "path": str(ablation_dir),
            "dry_run": ablation.get("dry_run"),
            "task": ablation.get("task"), "seed": ablation.get("seed"),
            "conditions": ablation.get("conditions"),
            "predefined_and_evolution_final_program_identical":
                ablation.get("predefined_and_evolution_final_program_identical"),
            "verdict": ablation.get("verdict"),
            "note": ablation.get("note"),
        },
        "llm": {"calls": llm_calls,
                "prompt_tokens": prompt if split else None,
                "completion_tokens": completion if split else None,
                "total_tokens": tokens, "cost_usd": None,
                "cost_note": "no per-token pricing in the artifacts",
                "model": ",".join(sorted(models)) or None,
                "n_programs": len(programs)},
        "exclusions": [
            {"path": str(artifacts / "W_R2WIN1"),
             "reason": "aborted (PYTHONPATH overwritten, arm A could not import rclpy); not pooled"},
            {"path": str(artifacts / "CANARY"), "reason": "pipeline canaries t90/t91; not pooled"},
            {"path": str(artifacts / "DRYRUN_*"),
             "reason": "synthetic offline self-checks (SYNTHETIC_DRY_RUN_NO_EVIDENCE)"},
            {"path": str(artifacts / "ABLATION_DRYRUN"), "reason": "synthetic ablation self-check"},
            {"path": "W_R2WIN2 T2 B/C rows (tag=main/rerun/rerun2)",
             "reason": "superseded by W_R2WIN3 tag=rerun3; kept for audit, not deleted"},
        ],
        "limitations": [
            "T2 chain: step 1 uses the driver 8-check gate; steps >= 2 use round2_lib.preflight_chain_step "
            "(canonical-pose gate belongs to the chain start only). displacement_m is recorded, not gated.",
            "D3 all arms pass SafetyLayer; B/C differ only by the repair loop.",
            "D4 success criterion P=0.060 m only; 12 mm is precision_pass, never success.",
            "D5 LLM author = flexcell_agent.llm_author via driver --author llm.",
            "D6 injection uses round2_lib sealed path (single request id, empty clear payload).",
            "Ablation author=template on purpose (LLM is not a variable there).",
            "Environment: after long windows the gz-transport /gazebo/worlds service can wedge "
            "(model list MISSING, reset respawn transport_ok=false); the lead restarted the stack "
            "before this window. A gz timeout is reported, never retried blindly.",
            "Arm A enforcement gap: the FSM issues its own motions inside the server; SafetyLayer "
            "can only veto before launch and verify afterwards.",
        ],
    }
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
    (artifacts / "cells_table_r3.md").write_text("\n".join(md) + "\n")
    print(json.dumps({"out": str(out_path), "cells": len(cell_list),
                      "ablation_verdict": summary["ablation"]["verdict"],
                      "llm_calls": llm_calls, "tokens": tokens}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
