#!/usr/bin/env python3
"""Unit tests for round2_lib.preflight_chain_step (chain step >= 2 gate).

Runs under pytest AND standalone (`python3 scripts/round2/test_chain_step.py`),
needs no ROS: FakeWorld + the real SafetyLayer are enough.

Each test names the defect it locks down; the doc is docs/evolution/ROUND2_CHAIN_FIX.md.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import round2_lib as L  # noqa: E402

from flexcell_agent.broker import FakeBackend, FakeWorld  # noqa: E402
from flexcell_safety.layer import SafetyLayer  # noqa: E402
from flexcell_safety.model import Verdict  # noqa: E402


def _driver():
    import live_program_run as LPR
    return LPR


def _layout():
    return _driver().load_layout()


def _definition():
    """Step 2 of T2: target_box_b -> zone_2 (spawn 0.20,-0.18; zone 0.25,0.05)."""
    return _driver().task_definition("T2", "chain", "target_box_b", "zone_2", _layout(), 21)


def _scene(offset=(0.0, 0.0, 0.0), *, keep_b=True, age_s=0.05, bend_to_zone=False):
    layout = _layout()
    positions = {name: spec["initial_position"] for name, spec in layout["objects"].items()}
    world = FakeWorld.create(names=tuple(positions), positions=positions, age_s=age_s)
    if bend_to_zone:
        zone = layout["zones"]["zone_2"]
        world.set_pose("target_box_b", [zone["x"], zone["y"], zone["place_z"],
                                       0.0, 0.0, 0.0, 1.0])
    elif any(offset):
        base = list(layout["objects"]["target_box_b"]["initial_position"])
        world.set_pose("target_box_b", [base[0] + offset[0], base[1] + offset[1],
                                        base[2] + offset[2], 0.0, 0.0, 0.0, 1.0])
    if not keep_b:
        world.objects.pop("target_box_b", None)
    return FakeBackend(world=world), world


def _chain_start_revision(backend):
    """Revision as it would be right after the chain-start reset + preflight."""
    return int(backend.snapshot().revision)


def _run(backend, *, previous_revision, step_index=2, safety=None, definition=None):
    definition = definition or _definition()
    safety = safety or SafetyLayer.from_file(L.LAYOUT_PATH)
    return L.preflight_chain_step(backend=backend, layout=_layout(), definition=definition,
                                 safety=safety, step_index=step_index,
                                 previous_revision=previous_revision)


class _RejectingSafety:
    def __init__(self, code="REJECT_TEST"):
        self.code = code

    def admit(self, request, world, robot):
        return Verdict(allowed=False, code=self.code, detail="stub rejection")


def test_displacement_12mm_allowed():
    """THE defect: a 12 mm nudge by step 1 must NOT void step 2."""
    backend, world = _scene(offset=(0.012, 0.0, 0.0))
    revision = _chain_start_revision(backend)
    world.set_pose("target_box_b", [0.2 + 0.012, -0.18, 0.0175, 0.0, 0.0, 0.0, 1.0])
    report, _ = _run(backend, previous_revision=revision)
    assert report["verdict"] == "VALID", report["reasons"]
    assert report["checks"]["object_available"] is True
    assert report["checks"]["target_not_already_satisfied"] is True
    assert report["checks"]["revision_advanced"] is True
    assert report["checks"]["safety_admitted"] is True
    assert report["displacement_gated"] is False
    assert abs(report["displacement_m"] - 0.012) < 1e-9, report["displacement_m"]
    return "displacement_m=%.6f criteria=%s" % (report["displacement_m"], report["criteria"])


def test_object_missing_rejected():
    backend, _ = _scene(keep_b=False)
    revision = 0
    report, _ = _run(backend, previous_revision=revision)
    assert report["verdict"] == "INVALID_INFRA"
    assert "object_available" in report["reasons"], report["reasons"]
    return "reasons=%s" % report["reasons"]


def test_target_already_satisfied_rejected():
    backend, _ = _scene(bend_to_zone=True)
    report, _ = _run(backend, previous_revision=0)
    assert report["verdict"] == "INVALID_INFRA"
    assert "target_not_already_satisfied" in report["reasons"], report["reasons"]
    assert "object_outside_zone_body" in report["reasons"], report["reasons"]
    return "reasons=%s" % report["reasons"]


def test_stale_snapshot_rejected():
    backend, world = _scene(offset=(0.012, 0.0, 0.0))
    # FakeWorld.set_pose() resets age_s to 0.05, so age the sample AFTER the move.
    world.age_s = 3.0
    report, _ = _run(backend, previous_revision=0)
    assert report["verdict"] == "INVALID_INFRA"
    assert "world_fresh" in report["reasons"], report["reasons"]
    return "age_s=%.2f reasons=%s" % (world.age_s, report["reasons"])


def test_revision_not_advanced_rejected():
    backend, _ = _scene(offset=(0.012, 0.0, 0.0))
    current = _chain_start_revision(backend)
    report, _ = _run(backend, previous_revision=current)
    assert report["verdict"] == "INVALID_INFRA"
    assert "revision_advanced" in report["reasons"], report["reasons"]
    return "previous=%s current=%s" % (report["previous_revision"],
                                       report["observed"]["world_revision"])


def test_safety_rejection_blocks_step():
    backend, _ = _scene(offset=(0.012, 0.0, 0.0))
    report, _ = _run(backend, previous_revision=0, safety=_RejectingSafety())
    assert report["verdict"] == "INVALID_INFRA"
    assert "safety_admitted" in report["reasons"], report["reasons"]
    assert report["safety_admission"][0]["code"] == "REJECT_TEST"
    return "codes=%s" % [item["code"] for item in report["safety_admission"]]


def test_step1_must_use_driver_gate():
    backend, _ = _scene(offset=(0.012, 0.0, 0.0))
    report, _ = _run(backend, previous_revision=0, step_index=1)
    assert report["verdict"] == "INVALID_INFRA"
    assert "step_index_valid" in report["reasons"], report["reasons"]
    return "step1_refused_by_chain_gate"


TESTS = [value for name, value in sorted(globals().items()) if name.startswith("test_")]


def main():
    failures = 0
    for test in TESTS:
        try:
            detail = test()
            print("[PASS] %-42s %s" % (test.__name__, detail or ""))
        except AssertionError as exc:
            failures += 1
            print("[FAIL] %-42s %s" % (test.__name__, exc))
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print("[ERROR] %-41s %s: %s" % (test.__name__, type(exc).__name__, exc))
    print("tests: %d, failed: %d" % (len(TESTS), failures))
    print("VERDICT %s" % ("CHAIN_STEP_TESTS_PASS" if not failures else "CHAIN_STEP_TESTS_FAIL"))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
