#!/usr/bin/env python3
"""Aggregate SHIFT4 rows: one row per (pair_id, arm), tag priority wins."""
import argparse, json
from collections import defaultdict
from pathlib import Path

ROOT = Path("/home/ros/agentic_workcell_ws")
TAG_RANK = {"shift4": 1, "shift4b": 2, "shift4c": 3, "shift4d": 4}


def load_rows(root: Path):
    rows = []
    for path in root.rglob("rows.jsonl"):
        rel = str(path.relative_to(root))
        if rel.startswith(("CANARY", "CANARY2")):
            continue
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            row["_src"] = rel
            rows.append(row)
    return rows


def pick_best(rows):
    best = {}
    for row in rows:
        key = (row.get("task_id"), row.get("arm"), row.get("pair_id"))
        rank = TAG_RANK.get(str(row.get("tag", "")), 0)
        candidate = (rank, str(row.get("recorded_at", "")))
        if key not in best or candidate > best[key][0]:
            best[key] = (candidate, row)
    return [entry[1] for entry in best.values()]


def classify(row):
    basis = str(row.get("success_basis") or "")
    if "INVALID_INFRA" in basis or row.get("qualification") == "INVALID_INFRA":
        return "invalid"
    if row.get("success") is True:
        return "success"
    return "failure"


def aggregate(rows):
    cells = defaultdict(lambda: defaultdict(int))
    for row in rows:
        cell = cells[(row.get("task_id"), row.get("arm"))]
        cell["n"] += 1
        cell[classify(row)] += 1
    return cells


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(ROOT / "artifacts/round2/SHIFT4"))
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()
    root = Path(args.root)
    rows = pick_best(load_rows(root))
    cells = aggregate(rows)
    report = {"root": str(root), "rows_used": len(rows), "cells": [], "totals": {}}
    totals = defaultdict(lambda: defaultdict(int))
    for (task, arm), cell in sorted(cells.items()):
        valid = cell["success"] + cell["failure"]
        entry = {"task": task, "arm": arm, "n": cell["n"], "valid": valid,
                 "success": cell["success"], "invalid_infra": cell["invalid"],
                 "tsr_pct": round(100.0 * cell["success"] / valid, 1) if valid else None}
        report["cells"].append(entry)
        for key in ("n", "success", "invalid"):
            totals[arm][key] += cell[key]
    for arm, cell in sorted(totals.items()):
        valid = cell["n"] - cell["invalid"]
        report["totals"][arm] = {"n": cell["n"], "valid": valid,
                                 "success": cell["success"],
                                 "invalid_infra": cell["invalid"],
                                 "tsr_pct": round(100.0 * cell["success"] / valid, 1) if valid else None}
    text = json.dumps(report, indent=2)
    print(text)
    if args.json_out:
        Path(args.json_out).write_text(text + chr(10))


if __name__ == "__main__":
    main()