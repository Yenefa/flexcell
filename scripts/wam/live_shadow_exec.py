#!/usr/bin/env python3
"""Execute a SHADOW fixture chunk through the real safety layer and the real arm.

The chunk is a hand-written fixed replay (is_model_inference=False). This script
proves the integration path -- chunk -> projection -> SafetyLayer.admit -> broker
-> ROS skill -- and nothing about any WAM model. It refuses to run when the chunk
provenance does not say shadow_fixture.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "flexcell"))

from flexcell_agent.broker import Broker
from flexcell_agent.capabilities import CapabilityCall
from flexcell_agent.ros_backend import RosBackend
from flexcell_safety.layer import SafetyLayer
from flexcell_wam.bridge import AdmissionBridge
from flexcell_wam.fixture import shadow_chunk
from flexcell_wam.types import Observation


def main():
    chunk = shadow_chunk()
    if chunk.source_kind != "hand_written_fixture":
        raise SystemExit("REFUSED: chunk is not a shadow fixture")
    import rclpy
    rclpy.init()
    backend = RosBackend(node_name="wam_shadow_live", world_ttl_s=0.0)
    executed = []
    try:
        safety = SafetyLayer.from_file(str(ROOT / "src/flexcell/flexcell_safety/layout.json"))
        broker = Broker(safety=safety, backend=backend, program_id="wam-shadow-live")

        def on_allowed(request, world, projection):
            # The bridge resolves an action into the capability parameters PLUS
            # provenance keys (action_representation/frame/source). The broker
            # validates strictly, so pass only the capability parameters here.
            accepted = ("x", "y", "z", "qx", "qy", "qz", "qw", "profile",
                        "deadline_ms")
            params = {k: v for k, v in dict(request.resolved).items() if k in accepted}
            result = broker.call(CapabilityCall(
                name=request.capability, params=params,
                request_id="wam-shadow-live-%s" % request.request_id))
            executed.append({
                "capability": request.capability,
                "params": dict(request.resolved),
                "status": result.status, "verified": bool(result.ok),
                "error_name": result.error_name, "detail": str(result.data.get("detail", "")),
                "data": {k: result.data.get(k) for k in
                         ("position_error_m", "has_reached_pose", "detail")},
            })
            return result

        bridge = AdmissionBridge(safety, program_id="wam-shadow-live",
                                 world_source=backend.snapshot,
                                 on_allowed=on_allowed)
        # Refresh the observation before EVERY action: a chunk predicted from an
        # old snapshot must not keep driving the arm after the first motion, and
        # the bridge correctly reports ERR_WAM_STALE when it is not refreshed.
        records = []
        for action in chunk.actions:
            observation = Observation(world=backend.snapshot(),
                                      instruction=chunk.instruction,
                                      source={"objects": "ground_truth_observe"})
            records.append(bridge.admit_action(action, observation, chunk))
        report = {
            "fixture_sha256": chunk.fixture_sha256,
            "source_kind": chunk.source_kind,
            "is_model_inference": False,
            "instruction": chunk.instruction,
            "admission": [{"index": r.index, "capability": r.capability,
                           "allowed": r.allowed, "code": r.code,
                           "stage": r.stage} for r in records],
            "executed": executed,
        }
        print(json.dumps(report, indent=2))
        return 0 if executed else 1
    finally:
        try:
            backend.close()
        except Exception:
            pass
        try:
            rclpy.shutdown()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
