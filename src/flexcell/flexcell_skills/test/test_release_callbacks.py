"""Exercise real server callbacks; substitute ROS transport and plant only.

No ROS installation, external processes, hardware, or network traffic. The
status constants come from the repository's .action definitions, not copies.
Run directly with Python or via pytest.
"""
import importlib.util
from pathlib import Path
import re
import sys
from types import ModuleType, SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[4]
SKILLS = ROOT / "src/flexcell/flexcell_skills"
sys.path.insert(0, str(SKILLS))
TARGET = [.12, -.15, .0175]
UP = [0., 0., 0., 1.]


def pose(xyz=TARGET):
    x, y, z = xyz
    return NS(position=NS(x=x, y=y, z=z), orientation=NS(x=0., y=0., z=0., w=1.))


def action(name):
    source = (SKILLS.parent / "flexcell_interfaces/action" / (name + ".action")).read_text()
    _, result, feedback = source.split("---")

    def message(text, default_fields):
        constants = {k: int(v) for k, v in re.findall(r"\buint\d+\s+(\w+)=(\d+)", text)}
        return type("Message", (), dict(default_fields, **constants))

    return NS(Result=message(result, dict(released=False, verified=False, has_measured_pose=False)),
              Feedback=message(feedback, {}))


def load(local_name):
    name = "flexcell_skills." + local_name
    spec = importlib.util.spec_from_file_location(name, SKILLS / "flexcell_skills" / (local_name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class StubNode:
    overrides = {}

    def __init__(self, name):
        self.parameters = {}
        self.subscriptions = {}

    def declare_parameter(self, key, default, *args, **kwargs):
        self.parameters[key] = NS(value=self.overrides.get(key, default))
        return self.parameters[key]

    def get_parameter(self, key):
        return self.parameters[key]

    def create_subscription(self, kind, topic, callback, *args, **kwargs):
        self.subscriptions[topic] = callback
        return Mock()

    def create_client(self, *args, **kwargs):
        return Mock()

    def create_service(self, *args, **kwargs):
        return Mock()

    def get_logger(self):
        return Mock()


def server_modules():
    stubs = {}

    def add(name, **attrs):
        m = ModuleType(name)
        vars(m).update(attrs)
        stubs[name] = m

    add("rclpy")
    add("rclpy.node", Node=StubNode)
    add("rclpy.action", ActionServer=Mock, ActionClient=Mock, CancelResponse=NS, GoalResponse=NS)
    add("rclpy.callback_groups", ReentrantCallbackGroup=NS)
    add("rclpy.executors", MultiThreadedExecutor=NS)
    add("rclpy.duration", Duration=NS)
    add("rclpy.time", Time=NS)
    add("rcl_interfaces.srv", GetParameters=NS)
    add("rcl_interfaces.msg", ParameterDescriptor=NS)
    add("std_srvs.srv", Trigger=NS(Request=NS))
    add("geometry_msgs.msg", Pose=pose, PoseStamped=NS)
    add("shape_msgs.msg", SolidPrimitive=NS)
    add("moveit_msgs.msg", AttachedCollisionObject=NS, CollisionObject=NS, PlanningScene=NS)
    add("moveit_msgs.srv", ApplyPlanningScene=NS, GetPlanningScene=NS)
    add("control_msgs.action", GripperCommand=NS(Goal=lambda: NS(command=NS())))
    add("flexcell_interfaces.srv", QueryCarry=NS)
    add("flexcell_interfaces.action", PlaceObject=action("PlaceObject"),
        VerifyObject=action("VerifyObject"), MoveToPose=NS)
    with patch.dict(sys.modules, stubs):
        common = load("common")
        return common, load("place_server"), load("verify_server")


COMMON, PLACE, VERIFY = server_modules()


def goal(**params):
    return NS(request=NS(object_name="target_box_b", **params), is_cancel_requested=False,
              abort=Mock(), succeed=Mock(), canceled=Mock(), publish_feedback=Mock())


class Rig:
    """Real PLACE, with no ROS actions. The command/scene calls are observable."""

    def __init__(self, backend="velocity_servo", skill="legacy", **overrides):
        self.handle = goal(motion_profile_id="demo_slow",
                           place_pose=NS(header=NS(frame_id="world"), pose=pose()))
        mtc = NS(MtcMotionClient=lambda node: Mock(audit=[]),
                 AttachedPointMotionClient=lambda node: Mock(audit=[]))
        params = dict(overrides, carry_backend=backend, skill_backend=skill, settle_time_s=0.)
        with patch.object(StubNode, "overrides", params), \
             patch.object(PLACE, "JsonlLog", return_value=Mock()), \
             patch.dict(sys.modules, {"flexcell_skills.mtc_motion": mtc}):
            self.server = s = PLACE.PlaceServer()
        self.motion = Mock(return_value=(
            NS(outcome=0, error_code=0, detail="stub motion", has_reached_pose=True,
               reached_pose=NS(pose=pose([.12, -.15, .19]))), None))
        s._m2p.call = self.motion
        if s._point:
            s._point.prepare_point.return_value = (True, "planned")
            s._point.call = self.motion
        if s._mtc:
            s._mtc.prepare.return_value = (True, "planned")
            s._mtc.call = self.motion
        s._backend_consistent = lambda: (True, "")
        s._scene = Mock()
        s._scene.is_attached.return_value = (True, None)
        s._scene.detach_to_world.return_value = (True, None)
        s._scene.add_box.return_value = (True, None)
        s._carry_release.wait_for_service.return_value = True
        self.ack = NS(success=True, message="stub acknowledgement")
        self.future = NS(done=lambda: True, result=lambda: self.ack)
        s._carry_release.call_async.return_value = self.future
        self.watch = Mock()
        self.watch.problem.return_value = ""
        self.watch.summary.return_value = {}
        self.pre = ([TARGET[0], TARGET[1], TARGET[2] + .012], UP)
        self.after = (TARGET, UP)
        self.sample = Mock(side_effect=self._sample)
        self.gripper = NS(position=.020, reached_goal=True, stalled=False, effort=10.)
        s._gripper.command = Mock(return_value=(self.gripper, None))
        self.settle = Mock(return_value=False)

    def _sample(self, name, **kwargs):
        return (self.after if self.server._carry_release.call_async.called else self.pre), None

    def execute(self):
        with patch.object(PLACE, "SnapshotWatch", return_value=self.watch), \
             patch.object(PLACE, "sample_gz_pose", self.sample), \
             patch.object(PLACE, "interruptible_sleep", self.settle):
            result = self.server._execute(self.handle)
        self.server._log.write.assert_called_once()
        self.row = self.server._log.write.call_args.args[0]
        assert self.row["error_code"] == result.error_code
        assert self.row["released"] == result.released
        assert not self.server._admission.locked()
        return result


class PlaceCallbackTests(unittest.TestCase):

    def test_both_sim_backends_and_planners_reach_the_actual_release_entry_point(self):
        for backend in ("velocity_servo", "detachable_joint"):
            for skill in ("legacy", "mtc"):
                with self.subTest(backend=backend, skill=skill):
                    rig = Rig(backend, skill)
                    result = rig.execute()
                    self.assertEqual(result.outcome, result.OUTCOME_SUCCEEDED, result.detail)
                    self.assertTrue(result.released and rig.row["carry_release_confirmed"])
                    self.assertEqual(rig.row["place_error_m"], 0.)
                    self.assertEqual(rig.motion.call_count, 3)
                    rig.server._gripper.command.assert_called_once()
                    rig.handle.succeed.assert_called_once()
                    self.assertIn("after_monotonic", rig.sample.call_args.kwargs)

    def test_invalid_place_goal_never_moves(self):
        for x in (float("nan"), float("inf"), True):
            rig = Rig()
            rig.handle.request.place_pose.pose.position.x = x
            result = rig.execute()
            self.assertEqual(result.error_code, result.ERR_INVALID_GOAL)
            rig.motion.assert_not_called()

    def test_corrupt_pre_release_pose_keeps_carry(self):
        for sample in (None, ([.12, -.15, float("nan")], UP), (TARGET, [0.] * 4)):
            rig = Rig()
            rig.pre = sample
            result = rig.execute()
            self.assertEqual(result.error_code, result.ERR_PLACE_FAILED)
            self.assertFalse(result.released)
            rig.server._carry_release.call_async.assert_not_called()
            rig.server._gripper.command.assert_not_called()

    def test_cancel_while_waiting_for_service_does_not_release(self):
        rig = Rig()

        def cancel(**kwargs):
            rig.handle.is_cancel_requested = True
            return True

        rig.server._carry_release.wait_for_service.side_effect = cancel
        result = rig.execute()
        self.assertEqual(result.outcome, result.OUTCOME_CANCELED)
        rig.server._carry_release.call_async.assert_not_called()
        rig.handle.canceled.assert_called_once()

    def test_cancel_during_sample_is_checked_before_dispatch(self):
        rig = Rig("detachable_joint", "mtc")

        def cancel(name, **kwargs):
            if "after_monotonic" in kwargs:
                rig.handle.is_cancel_requested = True
            return rig.pre, None

        rig.sample.side_effect = cancel
        result = rig.execute()
        self.assertEqual(result.outcome, result.OUTCOME_CANCELED)
        rig.server._carry_release.call_async.assert_not_called()

    def test_missing_or_non_boolean_ack_never_opens_gripper(self):
        for ack in (None, NS(), NS(success="yes"), NS(success=1), NS(success=False)):
            rig = Rig()
            rig.ack = ack
            result = rig.execute()
            self.assertEqual(result.error_code, result.ERR_PLACE_FAILED)
            self.assertFalse(result.released)
            rig.server._scene.detach_to_world.assert_not_called()
            rig.server._gripper.command.assert_not_called()

    def test_post_drop_invalid_geometry_does_not_refresh_or_retreat(self):
        for sample in (None, (TARGET, [0.] * 4), (TARGET, [0., float("inf"), 0., 1.]),
                       ([.12, float("nan"), .0175], UP), ([1., 2.], UP)):
            rig = Rig()
            rig.after = sample
            result = rig.execute()
            self.assertTrue(result.released)
            self.assertEqual(result.error_code, result.ERR_PLACE_FAILED)
            self.assertEqual(rig.motion.call_count, 2)
            rig.server._scene.add_box.assert_not_called()
            rig.handle.succeed.assert_not_called()

    def test_late_cancel_is_not_turned_into_success(self):
        rig = Rig()

        def cancel(name, **kwargs):
            if rig.server._carry_release.call_async.called:
                rig.handle.is_cancel_requested = True
            return rig._sample(name, **kwargs)

        rig.sample.side_effect = cancel
        result = rig.execute()
        self.assertTrue(result.released)
        self.assertEqual(result.outcome, result.OUTCOME_CANCELED)
        self.assertEqual(rig.motion.call_count, 2)

    def test_finite_position_outside_tolerance_is_failure_even_after_retreat(self):
        rig = Rig()
        rig.after = ([.182, -.15, .0175], UP)
        result = rig.execute()
        self.assertTrue(result.released)
        self.assertEqual(result.error_code, result.ERR_PLACE_FAILED)
        self.assertEqual(rig.motion.call_count, 3)


class OpeningCallbackTests(unittest.TestCase):

    def test_missing_and_closed_receipts_block_retreat_but_preserve_pose(self):
        for backend in ("velocity_servo", "detachable_joint"):
            for gripper in (None, True, NS(position=float("nan"), reached_goal=True, stalled=False),
                            NS(position=-.011, reached_goal=False, stalled=True),
                            NS(position=-.011, reached_goal=True, stalled=False)):
                with self.subTest(backend=backend, gripper=gripper):
                    rig = Rig(backend)
                    rig.server._gripper.command.return_value = (gripper, None)
                    result = rig.execute()
                    self.assertEqual(result.error_code, result.ERR_PLACE_FAILED)
                    self.assertTrue(rig.row["carry_release_confirmed"])
                    self.assertFalse(result.released or rig.row["retreat_completed"])
                    self.assertTrue(rig.row["object_at_target"])
                    self.assertEqual(rig.motion.call_count, 2)
                    rig.handle.abort.assert_called_once()

    def test_calibrated_and_commanded_thresholds_are_distinct(self):
        for reference, expect in ((.0104, True), (0., False)):
            rig = Rig(gripper_open_reference_m=reference)
            rig.gripper.position = .0104
            rig.gripper.reached_goal = False
            rig.gripper.stalled = True
            result = rig.execute()
            self.assertEqual(result.released, expect)
            self.assertEqual(result.outcome == result.OUTCOME_SUCCEEDED, expect)
            self.assertEqual(rig.row["release_aperture"]["within_tolerance"], expect)
            self.assertEqual(rig.row["retreat_completed"], expect)

    def test_rejection_before_executing_with_bad_configuration(self):
        for kwargs in (dict(release_aperture_tolerance_m=.01), dict(gripper_open_reference_m=.03),
                       dict(gripper_open_reference_m=float("nan")), dict(gripper_closed_position=.02),
                       dict(place_tolerance_m=float("inf")), dict(max_release_tilt_deg=float("nan"))):
            with self.assertRaises(ValueError):
                Rig(**kwargs)

    def test_failed_gripper_action_cannot_be_hidden_by_valid_pose(self):
        rig = Rig()
        rig.server._gripper.command.return_value = (rig.gripper, "gripper terminal status 6")
        result = rig.execute()
        self.assertFalse(result.released)
        self.assertEqual(result.error_code, result.ERR_PLACE_FAILED)
        self.assertTrue(rig.row["object_at_target"])
        self.assertIn("status 6", result.detail)
        self.assertEqual(rig.motion.call_count, 2)
        rig.server._gripper.command.assert_called_once_with(.020, require_succeeded=True)

    def test_gripper_client_checks_action_wrapper_only_when_requested(self):
        client = COMMON.GripperClient.__new__(COMMON.GripperClient)
        client._commands = None
        message = NS(reached_goal=True, position=.02)
        for status in (1, 2, 3, 4, 5, 6, "4", None):
            wrapped = NS(status=status, result=message)
            action = NS(accepted=True, get_result_async=lambda: NS(
                done=lambda: True, result=lambda: wrapped))
            client._cli = NS(wait_for_server=lambda **kw: True,
                             send_goal_async=lambda goal: NS(done=lambda: True, result=lambda: action))
            with patch.dict(sys.modules, {"action_msgs.msg": NS(GoalStatus=NS(STATUS_SUCCEEDED=4))}):
                result, error = client.command(.02, require_succeeded=True)
            self.assertIs(result, message)
            self.assertEqual(error is None, status == 4)
            self.assertEqual(client.command(.02), (message, None))  # PICK compatibility.


class VerifyCallbackTests(unittest.TestCase):

    def check(self, sample=(TARGET, UP), target=TARGET, tol=0., cancel=False):
        with patch.object(VERIFY, "JsonlLog", return_value=Mock()):
            node = VERIFY.VerifyServer()
        handle = goal(position_tolerance_m=tol, expected_pose=pose(target))

        def fake(name, **kwargs):
            self.assertIn("after_monotonic", kwargs)
            handle.is_cancel_requested = cancel
            return sample, "" if sample else "missing"

        with patch.object(VERIFY, "sample_gz_pose", side_effect=fake) as sampler:
            result = node._execute(handle)
        node._log.write.assert_called_once()
        return result, handle, sampler

    def test_verified_and_mismatch_remain_different(self):
        hit, handle, _ = self.check()
        self.assertEqual(hit.outcome, hit.OUTCOME_VERIFIED)
        self.assertTrue(hit.verified and hit.has_measured_pose)
        miss, handle, _ = self.check(sample=([.18, -.15, .0175], UP))
        self.assertEqual(miss.outcome, miss.OUTCOME_MISMATCH)
        self.assertTrue(miss.has_measured_pose and not miss.verified)
        handle.succeed.assert_called_once()  # A valid negative measurement.

    def test_bad_request_is_not_a_valid_mismatch(self):
        for tol in (-1., float("nan"), float("inf"), False):
            result, handle, sampler = self.check(tol=tol)
            self.assertEqual(result.outcome, result.OUTCOME_FAILED)
            sampler.assert_not_called()
            handle.abort.assert_called_once()
        result, _, _ = self.check(target=[0., float("nan"), 0.])
        self.assertEqual(result.outcome, result.OUTCOME_FAILED)

    def test_invalid_observation_is_not_a_measurement(self):
        for sample in (([float("nan"), 0., 0.], UP), (TARGET, [0.] * 4), ([False, 0., 0.], UP)):
            result, handle, _ = self.check(sample)
            self.assertEqual(result.error_code, result.ERR_WORLD_STATE_UNAVAILABLE)
            self.assertFalse(result.has_measured_pose or result.verified)
            handle.abort.assert_called_once()

    def test_cancel_after_sampler_started(self):
        result, handle, _ = self.check(cancel=True)
        self.assertEqual(result.outcome, result.OUTCOME_CANCELED)
        handle.canceled.assert_called_once()


class ReceiptFenceTests(unittest.TestCase):

    def test_cached_equal_future_and_invalid_stamps_cannot_cross_the_barrier(self):
        for stamp in (9.9, 10., 11., float("nan"), float("inf")):
            with patch.dict(COMMON._GZ_STREAM, {"poses": {"box": (TARGET, UP, stamp)}}), \
                 patch.object(COMMON, "_ensure_gz_pose_stream"), \
                 patch.object(COMMON.time, "monotonic", return_value=10.1):
                sample, _ = COMMON.sample_gz_pose("box", timeout_s=0, after_monotonic=10.)
                self.assertIsNone(sample)

    def test_new_sample_allowed_and_legacy_readers_still_accept_fresh_cache(self):
        with patch.dict(COMMON._GZ_STREAM, {"poses": {"box": (TARGET, UP, 10.05)}}), \
             patch.object(COMMON, "_ensure_gz_pose_stream"), \
             patch.object(COMMON.time, "monotonic", return_value=10.1):
            self.assertEqual(COMMON.sample_gz_pose("box", after_monotonic=10.), ((TARGET, UP), None))
            self.assertEqual(COMMON.sample_gz_pose("box"), ((TARGET, UP), None))


if __name__ == "__main__":
    unittest.main()
