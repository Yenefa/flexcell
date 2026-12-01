#!/usr/bin/env python3
"""Round-2 window aggregation: n / TSR / VCR / FRR / INVALID_INFRA / LLM usage.

Reads only artifacts (rows.jsonl + every episode_*.json under the window)."""
from __future__ import annotations
import collections, json, sys
from pathlib import Path

QUAL_SYNTHETIC = "SYNTHETIC_DRY_RUN_NO_EVIDENCE"


def load_rows(out: Path):
    rows = []
    path = out / "rows.jsonl"
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    return rows


def last_row_per_pair_arm(rows):
    seen = {}
    for row in rows:
        seen[(row["pair_id"], row["arm"])] = row   # last write wins (re-runs are new dirs anyway)
    return seen


def episodes(out: Path):
    return sorted(out.rglob("episode_*.json"))


def main(argv):
    out = Path(argv[1] if len(argv) > 1 else ".")
    rows = load_rows(out)
    latest = last_row_per_pair_arm(rows)
    by = collections.defaultdict(list)
    for (pair, arm), row in latest.items():
        by[(row["task_id"], row["arm"])].append(row)
    lines = []
    total = {"n": 0, "valid": 0, "succ": 0, "selfrep": 0, "verified_of_selfrep": 0,
             "false_report": 0, "invalid": 0, "expressibility": 0}
    lines.append("| task | arm | n | preflight VALID | success | TSR | self-reported | VCR | FRR | INVALID_INFRA |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for key in sorted(by):
        rs = by[key]
        n = len(rs)
        valid = [r for r in rs if r.get("preflight", "VALID") in (None, "VALID")
                 and r.get("success_basis") != "NOT_EXPRESSIBLE"]
        succ = [r for r in valid if r.get("success")]
        selfrep = [r for r in valid if r.get("self_reported_success")]
        ver_of_self = [r for r in selfrep if r.get("independent_success")]
        false_rep = [r for r in valid if r.get("self_reported_success")
                     and not r.get("independent_success")]
        invalid = [r for r in rs if r.get("preflight") not in (None, "VALID")]
        express = [r for r in rs if r.get("success_basis") == "NOT_EXPRESSIBLE"]
        tsr = ("%.0f%%" % (100.0 * len(succ) / len(valid))) if valid else "n/a"
        vcr = ("%.0f%%" % (100.0 * len(ver_of_self) / len(selfrep))) if selfrep else "n/a"
        frr = ("%.0f%%" % (100.0 * len(false_rep) / len(valid))) if valid else "n/a"
        lines.append("| %s | %s | %d | %d | %d | %s | %d | %s | %s | %d |"
                     % (key[0], key[1], n, len(valid), len(succ), tsr, len(selfrep), vcr,
                        frr, len(invalid)))
        total["n"] += n
        total["valid"] += len(valid)
        total["succ"] += len(succ)
        total["selfrep"] += len(selfrep)
        total["verified_of_selfrep"] += len(ver_of_self)
        total["false_report"] += len(false_rep)
        total["invalid"] += len(invalid)
        total["expressibility"] += len(express)
    lines.append("")
    lines.append("TOTAL n=%d valid=%d success=%d invalid_infra=%d expressibility=%d"
                 % (total["n"], total["valid"], total["succ"], total["invalid"],
                    total["expressibility"]))
    if total["valid"]:
        lines.append("TOTAL TSR=%.1f%%  VCR=%.1f%%  FRR=%.1f%%"
                     % (100.0 * total["succ"] / total["valid"],
                        100.0 * total["verified_of_selfrep"] / max(1, total["selfrep"]),
                        100.0 * total["false_report"] / total["valid"]))
    llm_runs = 0
    tokens = 0
    llm_episodes = 0
    for path in episodes(out):
        try:
            payload = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        calls = int(payload.get("llm_calls") or 0)
        llm_runs += calls
        tokens += int(payload.get("tokens") or 0)
        if str(payload.get("author_mode")) == "llm" and calls:
            llm_episodes += 1
    lines.append("LLM episodes_with_llm=%d llm_calls=%d tokens=%d"
                 % (llm_episodes, llm_runs, tokens))
    synthetic = [p for p in episodes(out)
                 if QUAL_SYNTHETIC in p.read_text(errors="ignore")[:4000]]
    lines.append("episode_files=%d synthetic_marked=%d" % (len(episodes(out)), len(synthetic)))
    text = "\n".join(lines)
    (out / "aggregate.md").write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
