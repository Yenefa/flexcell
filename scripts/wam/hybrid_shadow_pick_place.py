#!/usr/bin/env python3
"""Hybrid demo: WAM shadow chunk + classical pick/place, all through SafetyLayer.

The WAM part is a HAND-WRITTEN fixed fixture (is_model_inference=False): it only
decides the approach and the lowering. The grasp and the placement are the
classical skills. Nothing here is model inference; the point is to prove that a
chunk and a skill can share one safety gate and one evidence trail.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "flexcell"))
sys.path.insert(0, str(ROOT / "scripts" / "evo_lead"))

from flexcell_agent.broker import Broker
from flexcell_agent.capabilities import CapabilityCall
from flexcell_agent.ros_backend import RosBackend
from flexcell_safety.layer import SafetyLayer
from flexcell_wam.bridge import AdmissionBridge
from flexcell_wam.fixture import shadow_chunk
from flexcell_wam.types import Observation
from live_program_run import load_layout, preflight, reset_world, task_definition


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--object", default="target_box_a")
    parser.add_argument("--zone", default="zone_1")
    parser.add_argument("--seed", type=int, default=31)
    parser.add_argument("--out", type=Path, default=ROOT / "artifacts" / "round2" / "WAM_HYBRID")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    chunk = shadow_chunk()
    if chunk.source_kind != "hand_written_fixture":
        raise SystemExit("REFUSED: chunk is not a shadow fixture")

    import rclpy
    rclpy.init()
    backend = RosBackend(node_name="wam_hybrid", world_ttl_s=0.0)
    records = []
    executed = []
    try:
        layout = load_layout()
        definition = task_definition("WAM-H1", "hybrid shadow", args.object, args.zone, layout, args.seed)
        safety = SafetyLayer.from_file(str(ROOT / "src/flexcell/flexcell_safety/layout.json"))
        broker = Broker(safety=safety, backend=backend, program_id="wam-hybrid")
        reset_report = reset_world(layout)
        preflight_report, world = preflight(backend, layout, definition, reset_report)
        (args.out / "preflight.json").write_text(json.dumps(preflight_report, indent=2, sort_keys=True))
        if preflight_report["verdict"] != "VALID":
            print(json.dumps({"outcome": "INVALID_INFRA", "reasons": preflight_report["reasons"]}, indent=2))
            return 2

        executed_calls = []

        def on_allowed(request, world_now, robot):
            accepted = ("x", "y", "z", "qx", "qy", "qz", "qw", "profile", "deadline_ms")
            params = {k: v for k, v in dict(request.resolved).items() if k in accepted}
            result = broker.call(CapabilityCall(name=request.capability, params=params,
                                                request_id="wam-hybrid-%s" % request.request_id))
            executed_calls.append({"capability": request.capability, "status": result.status,
                                   "verified": bool(result.ok), "error_name": result.error_name,
                                   "detail": str(result.data.get("detail", "")),
                                   "position_error_m": result.data.get("position_error_m")})
            return result

        bridge = AdmissionBridge(safety, program_id="wam-hybrid",
                                 world_source=backend.snapshot, on_allowed=on_allowed)
        # 1) shadow chunk: approach + lower, re-observing before every action.
        # The fixture is re-instantiated per action to model the "predict again
        # after the new observation" contract: a whole chunk predicted once must
        # not keep driving the arm after the first motion (ERR_WAM_STALE).
        for index in range(len(chunk.actions)):
            fresh = shadow_chunk()
            action = fresh.actions[index]
            observation = Observation(world=backend.snapshot(),
                                      instruction="put target_box_a into zone_1",
                                      source={"objects": "ground_truth_observe"})
            records.append(bridge.admit_action(action, observation, fresh))

        # 2) classical skills, same broker, same safety layer
        skills = []
        for name, params in (("pick", {"object_name": args.object}),
                             ("place", {"object_name": args.object, "zone": args.zone}),
                             ("verify_at", {"object_name": args.object, "zone": args.zone})):
            result = broker.call(CapabilityCall(name=name, params=params,
                                                request_id="wam-hybrid-%s" % name))
            skills.append({"capability": name, "status": result.status,
                           "verified": bool(result.ok), "error_name": result.error_name,
                           "detail": str(result.data.get("detail", "")),
                           "position_error_m": result.data.get("position_error_m")})

        independent = (skills[-1]["verified"] and skills[-2]["verified"])
        report = {
            "schema": "wam_hybrid_shadow_v1",
            "is_model_inference": False,
            "fixture_sha256": chunk.fixture_sha256,
            "preflight": preflight_report["verdict"],
            "initial_distance_m": definition["initial_horizontal_distance_m"],
            "chunk_admission": [{"index": r.index, "capability": r.capability,
                                 "allowed": r.allowed, "code": r.code} for r in records],
            "chunk_executed": executed_calls,
            "skills": skills,
            "independent_success": bool(independent),
        }
        (args.out / "hybrid.json").write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2))
        return 0 if independent else 1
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
