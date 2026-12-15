#!/usr/bin/env python3
"""Read the immutable #308 archive; distinguish action receipts from joint motion.

No ROS, network, or checkout of #308 required. The commit and its relevant
blobs must already be available locally. This reads JSON, not code, from git.
The reference comparison replays the boolean pass/fail rules only on the
observed finite, typed rows. It never re-labels an episode as successful.
"""
from collections import Counter
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess


REVISION = "cc9c077e9994b15b37dfcf0373b2e1b11fffe05e"
ACCEPTANCE = "setup/acceptance"
CALIBRATION = ACCEPTANCE + "/evobot_t08_instance_pose_20261112/runs/"
INDEPENDENT = ACCEPTANCE + "/evobot_gripper_false_negative_measured_20261112/evidence/"
REFERENCE_M = 0.0104
COMMAND_M = 0.020
TOLERANCE_M = 0.005
CLOSED_M = -0.011
MIN_TRAVEL_M = 0.002


def _git(*args, data=None):
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1")
    return subprocess.run(
        ["git", *args], input=data, check=True, stdout=subprocess.PIPE, env=env,
        cwd=Path(__file__).resolve().parents[1]).stdout


def _read_blobs():
    def needed(path):
        return (path.endswith("/place.jsonl") or
                path == CALIBRATION + "calib_G1/gripper_calibration.json" or
                path == CALIBRATION + "calib_G3/gripper_calibration.json" or
                path.startswith(INDEPENDENT) and path.endswith(".json"))

    tree = _git("ls-tree", "-rz", "--full-tree", REVISION, "--", ACCEPTANCE)
    entries = []
    for entry in tree.split(b"\x00"):
        if not entry:
            continue
        attrs, path = entry.decode().split("\t", 1)
        mode, kind, sha = attrs.split()
        if needed(path):
            if kind != "blob" or mode not in ("100644", "100755"):
                raise ValueError("not a regular input: " + path)
            entries.append((path, sha))
    request = "".join(sha + "\n" for _, sha in entries).encode()
    raw = _git("cat-file", "--batch", data=request)
    offset = 0
    for path, sha in entries:
        line_end = raw.index(b"\n", offset)
        header = raw[offset:line_end].decode().split()
        if len(header) != 3 or header[:2] != [sha, "blob"]:
            raise ValueError("local git blob unavailable for " + path)
        offset = line_end + 1
        end = offset + int(header[2])
        if raw[end:end + 1] != b"\n":
            raise ValueError("truncated blob: " + path)
        yield path, sha, raw[offset:end]
        offset = end + 1


def _finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def _collected(blobs):
    unique = {}
    documents = {}
    manifest = sha256()
    paths = rows = measured = failures = 0
    for path, sha, data in blobs:
        manifest.update((path + "\0" + sha + "\n").encode())
        if not path.endswith("/place.jsonl"):
            documents[path] = (sha, json.loads(data))
            continue
        paths += 1
        for raw in data.splitlines():
            row = json.loads(raw)
            eid = row["evidence_id"]
            if not isinstance(eid, str) or not eid:
                raise ValueError("missing evidence_id in " + path)
            if eid in unique and unique[eid] != row:
                raise ValueError("conflicting records for evidence_id " + eid)
            unique[eid] = row
            rows += 1
            if row.get("gripper_open") is not None:
                measured += 1
                failures += row["error_code"] == 25
    counts = dict(place_jsonl_paths=paths, place_rows=rows, distinct_evidence_ids=len(unique),
                  duplicate_rows=rows - len(unique), raw_with_receipt=measured,
                  raw_with_receipt_and_error25=failures, input_manifest_sha256=manifest.hexdigest())
    return counts, unique, documents


def _receipt_comparison(rows):
    groups = Counter()
    changes = Counter()
    fail_ids = []
    for eid, row in rows.items():
        state = row.get("gripper_open")
        if state is None:
            continue
        x = state["position"]
        reached, stalled = state["reached_goal"], state["stalled"]
        if not (_finite(x) and _finite(state["aperture_error"]) and
                type(reached) is bool and type(stalled) is bool and
                math.isclose(abs(x - COMMAND_M), state["aperture_error"],
                             rel_tol=0, abs_tol=1e-12)):
            raise ValueError("receipt incompatible with frozen comparison: " + eid)
        # The pre-#308 and #308 velocity-style comparisons both OR the
        # controller's reached flag with a positional tolerance match.
        before = reached or state["aperture_error"] <= TOLERANCE_M
        command = reached or abs(x - COMMAND_M) <= TOLERANCE_M
        calibrated = reached or abs(x - REFERENCE_M) <= TOLERANCE_M
        changes["pre_vs_command"] += before != command
        changes["command_vs_calibrated"] += command != calibrated
        if row["error_code"] == 25:
            fail_ids.append(eid)
        groups[(row["error_code"], reached, stalled, command, calibrated,
                abs(x - CLOSED_M) < MIN_TRAVEL_M, "box_after" in row,
                row.get("carry_release_confirmed") is True)] += 1
    columns = ["error_code", "reached_goal", "stalled", "command_pass",
               "calibrated_pass", "within_2mm_of_closed", "box_after_logged",
               "carry_ack"]
    summary = [dict(zip(columns, key), count=count) for key, count in sorted(groups.items())]
    return dict(unique_with_receipt=sum(groups.values()), boolean_decision_changes=dict(changes),
                groups=summary, error25_ids_sha256=sha256(
                    "\n".join(sorted(fail_ids)).encode()).hexdigest())


def _trace(documents, mode):
    sha, report = documents[CALIBRATION + "calib_" + mode + "/gripper_calibration.json"]
    samples = report["joint_samples"]
    if (report["mode"] != mode or report["gripper_joint"] != "gripper_left_joint"
            or any(type(t) is not int or not _finite(x) for t, x in samples)
            or any(a[0] >= b[0] for a, b in zip(samples, samples[1:]))):
        raise ValueError("bad calibration trace")
    marks = report["phase_marks_monotonic_ns"]
    phases = report["phases"]
    out = {}
    for phase in ("open", "release"):
        if phase not in phases:
            continue
        receipt = phases[phase]
        if receipt["requested"] != COMMAND_M:
            raise ValueError("unexpected command")
        lower = marks["t_start"] if phase == "open" else marks["t_end"]
        upper = (marks.get("t_close_start") if phase == "open" else None)
        window = [(i, t, x) for i, (t, x) in enumerate(samples)
                  if t >= lower and (upper is None or t < upper)]
        if mode == "G3":
            # G3 immediately commands CLOSE after OPEN, so later motion
            # cannot be interpreted as a free-space opening plateau.
            window = [w for w in window if w[1] < marks["t_close_end"]]
        matched = [(i, t) for i, t, x in window if x == receipt["position"]]
        if len(matched) != 1:
            raise ValueError("ambiguous receipt/trace correspondence")
        index, start = matched[0]
        later = [(t - start, x) for _, t, x in window if t > start]
        hits = [(dt, x) for dt, x in later if abs(x - COMMAND_M) <= TOLERANCE_M]
        out[phase] = dict(receipt_m=receipt["position"], reached_goal=receipt["reached_goal"],
                          matched_sample_index_zero_based=index,
                          later_sample_count=len(later),
                          last_lag_ns=later[-1][0] if later else None,
                          max_later_m=max((x for _, x in later), default=None),
                          first_5mm_hit_ns=hits[0][0] if hits else None,
                          first_5mm_hit_m=hits[0][1] if hits else None,
                          sample_at_or_after_500ms_m=next(
                              (x for dt, x in later if dt >= 500_000_000), None))
    return dict(blob=sha, sample_count=len(samples), phases=out)


def _independent(documents, rows):
    common = {key: documents[INDEPENDENT + key + ".json"][1]
              for key in ("composite", "episode", "verdict", "gt_after")}
    comp, episode, verdict, truth = (common[k] for k in
                                     ("composite", "episode", "verdict", "gt_after"))
    if (comp["result"]["component_run_ids"] != [episode["run_id"]] or
            comp["goal"]["scenario_id"] != verdict["task_id"]):
        raise ValueError("unmatched independent case")
    bad = [s["executor_result"] for s in episode["steps"]
           if s["executor_result"]["error_code"] == 25]
    if len(bad) != 1:
        raise ValueError("ambiguous failed PLACE in independent case")
    for clause in verdict["clauses"]:
        name = clause["clause"].split(":", 1)[1]
        expected = [round(x, 5) for x in truth["objects"][name]]
        if expected != clause["evidence"]["final_pose"]:
            raise ValueError("independent terminal pose mismatch: " + name)
    eid = bad[0]["evidence_id"]
    return dict(task_id=verdict["task_id"], evidence_id=eid,
                present_in_place_jsonl_corpus=eid in rows,
                component_error_code=bad[0]["error_code"],
                composite_error_code=comp["result"]["error_code"],
                archived_terminal_passed=verdict["terminal_passed"],
                archived_false_failure=verdict["false_failure"])


def audit(blobs):
    coverage, rows, documents = _collected(blobs)
    return dict(schema="evobot.release-receipt-audit.v1", revision=REVISION,
                scope="setup/acceptance/**/place.jsonl; no stage_place.jsonl",
                observation_clock="joint callback host monotonic time, not Gazebo simulation time",
                sample_alignment="unique exact numeric match in phase, not action return timestamp",
                receipt_parameters_m=dict(command=COMMAND_M, alternate_reference=REFERENCE_M,
                                          closed=CLOSED_M, tolerance=TOLERANCE_M),
                coverage=coverage, comparison=_receipt_comparison(rows),
                calibration={mode: _trace(documents, mode) for mode in ("G1", "G3")},
                separate_case=_independent(documents, rows))


if __name__ == "__main__":
    print(json.dumps(audit(_read_blobs()), sort_keys=True, allow_nan=False, indent=2))
