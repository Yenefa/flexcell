#!/usr/bin/env python3
"""Build the ablation comparison table from completed experiment windows.

Usage:
  python3 scripts/evo/ablation.py \
      --arm A=results/armA --arm B=results/armB \
      --arm C=results/armC --arm C-no-verify=results/armCnv --out results/ablation

Each arm directory must contain summary.json and/or episodes.jsonl produced by
runner.py. Missing arms are reported as NOT_AVAILABLE, never dropped silently.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

EVO_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(EVO_DIR))

import metrics  # noqa: E402

CONTRASTS = (
    ("programmatic_control", "A", "B",
     "Programmatic control flow: static FSM vs agent author (no verification/evolution)."),
    ("self_evolution", "B", "C",
     "Self-evolution: B plus independent safety/verification and retained recovery."),
    ("independent_verification", "C", "C-no-verify",
     "Independent verification: C vs C without the independent verifier."),
)

ROW_METRICS = (
    ("task_success_rate", "Task success rate"),
    ("failure_recovery_rate", "Failure recovery rate"),
    ("verified_completion_rate", "Verified completion rate"),
    ("unsafe_action_rate", "Unsafe action rate"),
    ("safety_intervention_rate", "Safety intervention rate"),
    ("llm_api_calls_per_task", "LLM API calls / task"),
    ("skill_reuse_rate", "Skill reuse rate"),
    ("regression_failure_rate", "Regression failure rate"),
)


def load_arm(directory: Path) -> dict:
    summary_path = directory / "summary.json"
    episodes_path = directory / "episodes.jsonl"
    if summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    elif episodes_path.exists():
        summary = metrics.compute_metrics(episodes_path)
    else:
        raise SystemExit("arm directory has no summary.json or episodes.jsonl: %s" % directory)
    summary["_episodes"] = metrics.load_episodes(episodes_path) if episodes_path.exists() else []
    return summary


def fmt(value, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, (int, float)):
        return ("%." + str(digits) + "f") % float(value)
    return str(value)


def metric_cell(summary: dict, name: str) -> str:
    item = summary.get("metrics", {}).get(name, {})
    value = item.get("value")
    if isinstance(value, dict):
        return "p50 %s / p95 %s" % (fmt(value.get("p50")), fmt(value.get("p95")))
    ci = item.get("ci95_wilson")
    if ci and ci[0] is not None:
        return "%s [%s, %s]" % (fmt(value), fmt(ci[0]), fmt(ci[1]))
    return fmt(value)


def contrast_row(name: str, left: dict, right: dict) -> dict:
    paired = metrics.paired_comparison(left["_episodes"], right["_episodes"])
    deltas = {}
    for metric, _label in ROW_METRICS:
        a = left.get("metrics", {}).get(metric, {}).get("value")
        b = right.get("metrics", {}).get(metric, {}).get("value")
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            deltas[metric] = b - a
        else:
            deltas[metric] = None
    return {"contrast": name, "left": left.get("arm"), "right": right.get("arm"),
            "paired": paired, "deltas": deltas}


def markdown(arms: dict, contrasts: list, out: Path) -> str:
    order = [name for name in ("A", "B", "C", "C-no-verify") if name in arms]
    order += [name for name in arms if name not in order]
    lines = ["# EvoBot/FlexCell ablation table", "",
             "Generated from runner.py window directories only. Synthetic dry-run",
             "windows are marked in the arm table; they are not experimental evidence.",
             ""]
    lines.append("| Metric | " + " | ".join(order) + " |")
    lines.append("| --- | " + " | ".join("---" for _ in order) + " |")
    lines.append("| Qualification | " + " | ".join(
        str(arms[name].get("qualification", "n/a")) for name in order) + " |")
    lines.append("| Eligible trials (n) | " + " | ".join(
        str(arms[name].get("n_eligible", "n/a")) for name in order) + " |")
    for metric, label in ROW_METRICS:
        lines.append("| " + label + " | " + " | ".join(
            metric_cell(arms[name], metric) for name in order) + " |")
    lines.append("| Latency p50/p95 (s) | " + " | ".join(
        metric_cell(arms[name], "execution_latency_s") for name in order) + " |")
    lines.append("| Tokens total | " + " | ".join(
        str(arms[name].get("metrics", {}).get("token_consumption", {}).get("value", {}).get("total_tokens", "n/a"))
        for name in order) + " |")
    lines += ["", "## Planned contrasts", "",
              "| Contrast | Arms | Paired n | both | left only | right only | McNemar p |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for row in contrasts:
        paired = row["paired"]
        lines.append("| %s | %s vs %s | %d | %d | %d | %d | %s |" % (
            row["contrast"], row["left"], row["right"], paired["paired_trials"],
            paired["both"], paired["a_only"], paired["b_only"],
            fmt(paired["mcnemar_p_two_sided"])))
    lines += ["", "## Delta detail (right minus left)", ""]
    for row in contrasts:
        lines.append("### " + row["contrast"])
        for metric, _label in ROW_METRICS:
            lines.append("- " + metric + ": " + fmt(row["deltas"].get(metric)))
        lines.append("")
    text = "\n".join(lines) + "\n"
    (out / "ablation.md").write_text(text, encoding="utf-8")
    return text


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arm", action="append", required=True,
                    help="NAME=DIRECTORY, repeatable")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    arms = {}
    for item in args.arm:
        if "=" not in item:
            raise SystemExit("--arm must be NAME=DIRECTORY: %r" % item)
        name, directory = item.split("=", 1)
        arms[name] = load_arm(Path(directory))
    args.out.mkdir(parents=True, exist_ok=True)
    contrasts = []
    for name, left, right, description in CONTRASTS:
        if left in arms and right in arms:
            row = contrast_row(name, arms[left], arms[right])
            row["description"] = description
            contrasts.append(row)
        else:
            contrasts.append({"contrast": name, "left": left, "right": right,
                              "description": description,
                              "paired": {"paired_trials": 0, "both": 0, "a_only": 0,
                                         "b_only": 0, "neither": 0,
                                         "mcnemar_p_two_sided": None},
                              "deltas": {m: None for m, _ in ROW_METRICS},
                              "status": "NOT_AVAILABLE"})
    public = {name: {key: value for key, value in summary.items()
                     if key != "_episodes"}
              for name, summary in arms.items()}
    (args.out / "ablation.json").write_text(
        json.dumps({"arms": public, "contrasts": contrasts}, indent=2,
                   sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    text = markdown(arms, contrasts, args.out)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
