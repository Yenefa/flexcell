"""Offline checks for the #308 receipt census; no revision fetch in CI."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "scripts"))
import release_receipt_audit as audit


def row(eid="B1", position=.0104, reached=True, code=0):
    return dict(evidence_id=eid, error_code=code, gripper_open=dict(
        position=position, reached_goal=reached, stalled=not reached,
        aperture_error=abs(position - .02)), carry_release_confirmed=True)


def blob(record, path="f/place.jsonl"):
    return path, "fixture", json.dumps(record).encode()


def trace(samples):
    return {audit.CALIBRATION + "calib_G1/gripper_calibration.json": (
        "fixture", dict(mode="G1", gripper_joint="gripper_left_joint",
                        joint_samples=samples,
                        phase_marks_monotonic_ns=dict(t_start=1, t_close_start=100),
                        phases={"open": dict(requested=.02, position=.0104, reached_goal=True)}))}


class AuditTests(unittest.TestCase):

    def test_duplicates_counted_once(self):
        counts, unique, _ = audit._collected([blob(row()), blob(row(), "copy/place.jsonl")])
        self.assertEqual(counts["duplicate_rows"], 1)
        self.assertEqual(counts["raw_with_receipt"], 2)
        self.assertEqual(audit._receipt_comparison(unique)["unique_with_receipt"], 1)

    def test_conflicting_duplicate_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "conflicting"):
            audit._collected([blob(row()), blob(row(position=.011))])

    def test_missing_evidence_id_is_not_an_observation(self):
        with self.assertRaisesRegex(ValueError, "missing evidence_id"):
            audit._collected([blob(row(eid=""))])

    def test_outcomes_including_retreat_errors_are_not_collapsed(self):
        unique = {v["evidence_id"]: v for v in (
            row(), row("B2", code=30), row("B3", -.011, False, 25), row("B4", .0104, False, 25))}
        summary = audit._receipt_comparison(unique)
        self.assertEqual(summary["boolean_decision_changes"],
                         {"pre_vs_command": 0, "command_vs_calibrated": 1})
        self.assertEqual(len(summary["groups"]), 4)
        self.assertEqual(sum(g["count"] for g in summary["groups"]), 4)

    def test_incompatible_legacy_error_not_replayed(self):
        obs = row()
        obs["gripper_open"]["aperture_error"] = .8
        with self.assertRaisesRegex(ValueError, "incompatible"):
            audit._receipt_comparison({"run": obs})

    def test_nonfinite_and_boolean_values_do_not_enter_counts(self):
        for p in (float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                audit._receipt_comparison({"run": row(position=p)})

    def test_phase_alignment_cannot_reuse_later_reopen(self):
        record = trace([(1, 0.), (10, .0104), (20, .012), (105, .0104), (120, .02)])
        phase = audit._trace(record, "G1")["phases"]["open"]
        self.assertEqual(phase["later_sample_count"], 1)
        self.assertIsNone(phase["first_5mm_hit_ns"])

    def test_order_and_ambiguous_matches_are_rejected(self):
        for samples in ([(2, .0104), (3, .0104)], [(2, .0104), (1, .02)], [(1, .01040001)]):
            with self.assertRaises(ValueError):
                audit._trace(trace(samples), "G1")

    def test_hit_is_time_after_corresponding_sample_not_absolute_timestamp(self):
        phase = audit._trace(trace([(2, .0104), (27, .01499), (91, .0151)]), "G1")["phases"]["open"]
        self.assertEqual(phase["first_5mm_hit_ns"], 89)


if __name__ == "__main__":
    unittest.main()
