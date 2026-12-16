"""No-model contract tests. The tiny stand-in bytes are not production images."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

import smolvla_probe as probe


class InputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        self.obs_path = self.d / "observation.json"
        self.blobs = {"main": b"stand-in camera bytes A", "wrist": b"stand-in camera bytes B"}
        for role, data in self.blobs.items():
            (self.d / f"{role}.png").write_bytes(data)
        self.o = {
            "schema": probe.OBS_SCHEMA, "run_id": "contract-test-only", "seq": 1,
            "episode_sha256": "3" * 64, "embodiment": probe.SPACE, "task": "pick up the cube",
            "decision_time_ns": 1_900_000_000_000_000_000, "state": [0.0] * 8,
        }
        self.o["frames"] = {
            role: {"file": f"{role}.png", "sha256": probe.sha(data),
                   "captured_at_ns": self.o["decision_time_ns"] - 10_000_000}
            for role, data in self.blobs.items()
        }

    def read(self, o=None):
        self.obs_path.write_text(json.dumps(self.o if o is None else o), encoding="utf-8")
        return probe.read_observation(self.obs_path)

    def test_valid_digests(self):
        raw, decoded, frames = self.read()
        self.assertEqual(raw, self.obs_path.read_bytes())
        self.assertEqual(decoded, self.o)
        self.assertEqual(frames, self.blobs)

    def test_checkpoint_reject_wrong_hash(self):
        (self.d / "config.json").write_text("{}", encoding="utf-8")
        (self.d / "model.safetensors").write_bytes(b"a small stand-in, not a model")
        with self.assertRaisesRegex(ValueError, "checkpoint SHA256"):
            probe.local_checkpoint(self.d, probe.WEIGHT_SHA)

    def test_bad_frame_content(self):
        (self.d / "wrist.png").write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.read()

    def test_exact_shape_and_number(self):
        for state in ([0.0] * 7, [True] + [0.0] * 7, [float("inf")] + [0.0] * 7):
            o = dict(self.o, state=state)
            with self.subTest(state=state), self.assertRaisesRegex(ValueError, "8 finite"):
                self.read(o)

    def test_reject_omx(self):
        with self.assertRaisesRegex(ValueError, "EvoBot states"):
            self.read(dict(self.o, embodiment="openmanipulator_x"))

    def test_reject_zero_seq(self):
        with self.assertRaisesRegex(ValueError, "seq"):
            self.read(dict(self.o, seq=0))

    def test_reject_stale_or_future_capture(self):
        for age in (100_000_001, -1):
            o = deepcopy(self.o)
            o["frames"]["main"]["captured_at_ns"] = o["decision_time_ns"] - age
            with self.subTest(age=age), self.assertRaisesRegex(ValueError, "timestamp"):
                self.read(o)

    def test_reject_skew(self):
        self.o["frames"]["main"]["captured_at_ns"] -= 25_000_001
        with self.assertRaisesRegex(ValueError, "timestamps differ"):
            self.read()

    def test_reject_path_traversal(self):
        self.o["frames"]["main"]["file"] = "../main.png"
        with self.assertRaisesRegex(ValueError, "basename"):
            self.read()

    def test_reject_duplicate_frame_bytes(self):
        self.o["frames"]["wrist"]["sha256"] = self.o["frames"]["main"]["sha256"]
        with self.assertRaisesRegex(ValueError, "distinct evidence"):
            self.read()

    def test_reject_duplicate_keys(self):
        self.obs_path.write_bytes(b'{"schema":"X","schema":"Y"}')
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            probe.read_observation(self.obs_path)

if __name__ == "__main__":
    unittest.main()
