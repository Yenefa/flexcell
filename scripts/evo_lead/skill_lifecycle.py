#!/usr/bin/env python3
"""Skill lifecycle for Round II: promote a verified recovery, then reuse it.

A candidate is promoted only when (a) an episode shows the task completing with
independent verification, and (b) at least one regression episode completes with
independent verification too. Reuse is a lookup with a logged retrieval record,
so "the system used the skill" is auditable rather than implied.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "flexcell"))
from flexcell_evolution.episode import Episode  # noqa: E402
from flexcell_evolution.retain import SkillStore  # noqa: E402


def load_episodes(paths):
    episodes = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            files = sorted(path.rglob("episode_*.json"))
        else:
            files = [path]
        for item in files:
            episodes.append(Episode.from_dict(json.loads(Path(item).read_text())))
    return episodes


def successful(episode):
    return bool(episode.independent_success and "object_at_zone" in episode.verified_postconditions)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--pattern", required=True)
    parser.add_argument("--evidence", nargs="+", default=[])
    parser.add_argument("--regression", nargs="+", default=[])
    parser.add_argument("--reuse-log", type=Path, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    store = SkillStore(args.store)
    candidate = store.latest(args.pattern)
    if candidate is None:
        print(json.dumps({"ok": False, "reason": "no candidate for %s" % args.pattern}))
        return 2
    evidence = load_episodes(args.evidence)
    regression = load_episodes(args.regression)
    evidence_ok = [e for e in evidence if successful(e)]
    regression_ok = [e for e in regression if successful(e)]
    report = {
        "pattern": args.pattern,
        "candidate": candidate.skill_id,
        "state_before": candidate.state,
        "evidence_episodes": len(evidence),
        "evidence_verified": len(evidence_ok),
        "regression_episodes": len(regression),
        "regression_verified": len(regression_ok),
    }
    if not evidence_ok:
        report.update(ok=False, reason="no independently verified evidence")
        print(json.dumps(report, indent=2))
        return 3
    if not regression_ok:
        report.update(ok=False, reason="no independently verified regression")
        print(json.dumps(report, indent=2))
        return 3
    report["ok"] = True
    if not args.dry_run:
        candidate.independent_verified = True
        promoted = store.promote(
            candidate, regression_passed=True,
            evidence=["episode:%s" % e.program_id for e in evidence_ok] +
                     ["regression:%s" % e.program_id for e in regression_ok])
        report["promoted"] = promoted.skill_id
        if args.reuse_log is not None:
            args.reuse_log.parent.mkdir(parents=True, exist_ok=True)
            with args.reuse_log.open("a") as handle:
                handle.write(json.dumps({
                    "retrieval": "promote", "pattern": args.pattern,
                    "skill_id": promoted.skill_id, "spec": promoted.spec,
                    "evidence": report["evidence_verified"],
                    "regression": report["regression_verified"],
                }, sort_keys=True) + chr(10))
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
