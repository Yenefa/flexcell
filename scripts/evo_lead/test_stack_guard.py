"""Offline unit tests for the stack guard classifier (no ROS, no subprocess)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stack_guard import classify

OK_ACTIONS = {"action /observe": "OK", "action /pick_object": "OK"}


def test_healthy():
    health = {"ok": True, "checks": dict(OK_ACTIONS, **{"gz world models": "OK"}),
              "hard_fail": []}
    v = classify(health, {"ok": True})
    assert v["verdict"] == "HEALTHY" and v["healthy"] is True


def test_wedged_gz_with_live_ros_actions():
    health = {"ok": False, "checks": dict(OK_ACTIONS, **{"gz world models": "MISSING"}),
              "hard_fail": ["gz world models"]}
    v = classify(health, {"ok": False, "error": "timeout"})
    assert v["verdict"] == "GZ_TRANSPORT_WEDGED" and v["wedge"] is True


def test_stack_down():
    health = {"ok": False, "checks": {}, "hard_fail": ["x"]}
    v = classify(health, {"ok": False})
    assert v["verdict"] == "STACK_DOWN"


def test_degraded_is_not_healthy():
    health = {"ok": False, "checks": dict(OK_ACTIONS, **{"gz world models": "OK"}),
              "hard_fail": ["controller arm_controller"]}
    v = classify(health, {"ok": True})
    assert v["healthy"] is False and v["verdict"] == "DEGRADED"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn(); print("PASS", name)
