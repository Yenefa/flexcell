#!/usr/bin/env python3
"""FlexCell Place skill server (Week 1).

Approach (hover, descend) -> detach + open gripper -> verify drop -> retreat.
Requires the object to be currently attached (planning scene check). The drop
is verified by ground truth: the box must settle within tolerance of the place
pose, otherwise PLACE_FAILED - honest either way.
"""

import threading
import time
import math

import rclpy
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rcl_interfaces.srv import GetParameters
from rcl_interfaces.msg import ParameterDescriptor

from std_srvs.srv import Trigger

from flexcell_interfaces.action import PlaceObject
from flexcell_interfaces.srv import QueryCarry

from flexcell_skills.contracts.skill_result import derive_status
from flexcell_skills.placement_observation import finite_number, valid_position, valid_sample
from flexcell_skills.release_attitude import attitude_gate, tilt_deg
from flexcell_skills.release_aperture import (
    DEFAULT_CLOSED_M, DEFAULT_TOLERANCE_M, receipt_fields,
    release_aperture_verdict, valid_configuration)
from flexcell_skills.joint_follow import SnapshotWatch, follow_failure_detail, check_backend_parameter
from flexcell_skills.common import (
    GripperClient, JsonlLog, MoveToPoseClient, PlanningSceneOps,
    crash_detail, interruptible_sleep, new_evidence, pose_msg,
    sample_gz_pose, wait_future)

R = PlaceObject.Result
F = PlaceObject.Feedback

PHASES = {
    'VALIDATING': F.PHASE_VALIDATING,
    'APPROACHING': F.PHASE_APPROACHING,
    'RELEASING': F.PHASE_RELEASING,
    'VERIFYING': F.PHASE_VERIFYING,
    'RETREATING': F.PHASE_RETREATING,
}


# A negative limit means the pre-release attitude gate is disabled. This is
# the single source of truth for both the declared parameter default and the
# instance attribute, so fixtures that bypass __init__ inherit the same
# opt-out behaviour instead of raising AttributeError (CI finding 2026-11-07).
DISABLED_RELEASE_TILT_DEG = -1.0


class PlaceServer(Node):

    # Class-level default: __init__ overwrites it from the declared parameter.
    # Objects built with PlaceServer.__new__ in offline tests inherit the
    # opt-out value, matching the "declare nothing -> no gate" contract.
    _max_release_tilt = DISABLED_RELEASE_TILT_DEG
    _gripper_open_reference = 0.0
    _gripper_closed = DEFAULT_CLOSED_M
    _release_aperture_tolerance_m = DEFAULT_TOLERANCE_M

    def __init__(self):
        super().__init__('place_server')

        self.declare_parameter('move_to_pose_action', '/move_to_pose')
        self.declare_parameter('skill_backend', 'legacy')
        self.declare_parameter('record_execution_commands', False)
        self.declare_parameter('gripper_action', '/gripper_controller/gripper_cmd')
        self.declare_parameter('gripper_open_position', 0.02)
        # Receipt position may precede settling. No inferred 10.4 mm limit.
        self.declare_parameter('gripper_open_reference_m', 0.0)
        self.declare_parameter('gripper_closed_position', DEFAULT_CLOSED_M)
        self.declare_parameter('release_aperture_tolerance_m', DEFAULT_TOLERANCE_M)
        self.declare_parameter('release_hover_m', 0.10)
        self.declare_parameter('release_clearance_m', 0.012)
        self.declare_parameter('carry_offset_m', 0.16)
        self.declare_parameter('place_tolerance_m', 0.06)
        self.declare_parameter('settle_time_s', 1.0)
        self.declare_parameter('retreat_m', 0.10)
        self.declare_parameter('carry_stop_topic', '/flexcell/carry_stop')
        self.declare_parameter('carry_release_service', '/flexcell/carry_release')
        self.declare_parameter('carry_backend', 'teleport', ParameterDescriptor(read_only=True))
        self.declare_parameter('carry_query_service', '/flexcell/carry_snapshot')
        self.declare_parameter('carry_parameters_service', '/carry_server/get_parameters')
        self.declare_parameter('object_size', [0.035, 0.035, 0.035])
        self.declare_parameter('max_release_tilt_deg', DISABLED_RELEASE_TILT_DEG)
        self.declare_parameter('default_deadline_ms', 30000)
        self.declare_parameter('motion_profile_names', ['demo_veryslow', 'demo_slow', 'demo_default'])
        self.declare_parameter('default_motion_profile', 'demo_slow')
        self.declare_parameter('log_dir', '~/.ros/flexcell')
        from flexcell_skills import known_objects
        known_objects.configure(self.declare_parameter(
            'tracked_objects', list(known_objects.DEFAULT_OBJECTS)).value)
        self.declare_parameter('log_file', 'place.jsonl')

        gp = self.get_parameter
        self._mtc = None
        skill_backend = gp('skill_backend').value
        if skill_backend not in ('legacy', 'mtc'):
            raise ValueError('unsupported skill_backend %r' % skill_backend)
        if skill_backend == 'mtc':
            from flexcell_skills.mtc_motion import MtcMotionClient
            self._mtc = MtcMotionClient(self)
        self._m2p = MoveToPoseClient(self, gp('move_to_pose_action').value)
        self._gripper = GripperClient(self, gp('gripper_action').value,
                                      telemetry=gp('record_execution_commands').value)
        self._scene = PlanningSceneOps(self)
        self._gripper_open = float(gp('gripper_open_position').value)
        self._gripper_open_reference = gp('gripper_open_reference_m').value
        self._gripper_closed = gp('gripper_closed_position').value
        self._release_aperture_tolerance_m = gp('release_aperture_tolerance_m').value
        if not valid_configuration(self._gripper_open, self._gripper_open_reference,
                                   self._gripper_closed, self._release_aperture_tolerance_m):
            raise ValueError('invalid PLACE aperture configuration')
        self._hover = float(gp('release_hover_m').value)
        self._clearance = float(gp('release_clearance_m').value)
        self._carry = float(gp('carry_offset_m').value)
        self._tol = float(gp('place_tolerance_m').value)
        self._settle = float(gp('settle_time_s').value)
        self._retreat = float(gp('retreat_m').value)
        self._carry_release = self.create_client(
            Trigger, gp('carry_release_service').value,
            callback_group=ReentrantCallbackGroup())
        self._carry_backend = gp('carry_backend').value
        self._point = None
        if skill_backend == 'legacy' and self._carry_backend == 'detachable_joint':
            from flexcell_skills.mtc_motion import AttachedPointMotionClient
            self._point = AttachedPointMotionClient(self)
        self._carry_query = self.create_client(
            QueryCarry, gp('carry_query_service').value,
            callback_group=ReentrantCallbackGroup())
        self._carry_parameters = self.create_client(
            GetParameters, gp('carry_parameters_service').value,
            callback_group=ReentrantCallbackGroup())
        self.create_service(Trigger, '/flexcell/place_ready', self._on_ready)
        self._size = list(gp('object_size').value)
        self._max_release_tilt = float(gp('max_release_tilt_deg').value)
        if (not all(finite_number(v) for v in (
                self._tol, self._settle, self._max_release_tilt, self._gripper_open,
                self._clearance, self._hover, self._carry, self._retreat))
                or self._tol <= 0 or self._settle < 0):
            raise ValueError('invalid PLACE metric, tolerance or settle interval')
        # One declared contract: the gate exists only where the level-release
        # solver can run. A legacy profile cannot level the release, so a gate
        # there would lift, carry and only then refuse - a late surprise, not
        # a fix. Refuse the configuration instead of failing the task later.
        if self._max_release_tilt >= 0.0 and (
                gp('skill_backend').value != 'mtc'
                or gp('carry_backend').value != 'detachable_joint'):
            raise RuntimeError(
                'max_release_tilt_deg requires skill_backend=mtc on the '
                'detachable_joint carry; the legacy path cannot level the '
                'release, so the gate would only fail after the carry')
        self._deadline = int(gp('default_deadline_ms').value)
        self._profiles = list(gp('motion_profile_names').value)
        self._default_profile = gp('default_motion_profile').value
        self._log = JsonlLog(self, gp('log_dir').value, gp('log_file').value)

        self._admission = threading.Lock()
        self._seq = 0

        self._server = ActionServer(
            self, PlaceObject, 'place_object',
            execute_callback=self._execute,
            goal_callback=lambda req: GoalResponse.ACCEPT,
            cancel_callback=lambda gh: CancelResponse.ACCEPT,
            callback_group=ReentrantCallbackGroup())

        self.get_logger().info(
            'Place server up | hover=%.2fm carry_offset=%.2fm tol=%.3fm'
            % (self._hover, self._carry, self._tol))

    def _feedback(self, gh, name, t0):
        fb = F()
        fb.phase = PHASES[name]
        fb.elapsed_ms = int((time.monotonic() - t0) * 1000)
        gh.publish_feedback(fb)

    def _motion(self, position, profile, request_id, cancel_check=None, target_object=None):
        client = getattr(self, '_mtc', None) or self._m2p
        if target_object is not None:
            if cancel_check and cancel_check():
                return None, 0, 'canceled before attached-point planning; carry held'
            client = self._point
            measured, error = sample_gz_pose(target_object, max_age_s=.5)
            if not valid_sample(measured):
                return None, 0, 'attached object sample unavailable; carry held: ' + str(error)
            planned, reason = client.prepare_point(target_object, measured, position, profile, self._deadline)
            if not planned:
                return None, 0, 'attached-point planning failed; carry held: ' + reason
        res, err = client.call(position, profile=profile,
                                  deadline_ms=self._deadline, request_id=request_id,
                                  cancel_check=cancel_check)
        if err is not None:
            return None, 0, err
        return res, int(res.error_code), res.detail

    def _on_ready(self, _request, response):
        # Readiness is checked from THIS participant, using the client's graph.
        # An external node discovering the task action is not sufficient.
        response.success = self._carry_release.wait_for_service(timeout_sec=2.0)
        response.message = ('PLACE release dependency ready' if response.success
                            else 'PLACE cannot discover carry release service')
        return response

    def _backend_consistent(self):
        return check_backend_parameter(self._carry_parameters, GetParameters, self._carry_backend)

    def _execute(self, goal_handle):
        t0 = time.monotonic()
        goal = goal_handle.request
        self._seq += 1
        rid, evidence = new_evidence(goal.object_name, self._seq)
        res = R()
        rec = {
            'request_id': rid, 'evidence_id': evidence,
            'object_name': goal.object_name,
            'profile': goal.motion_profile_id or self._default_profile,
        }
        follow = None
        point = None

        def finish(outcome, error, detail, motion_err=0):
            if follow is not None:
                rec['joint_follow_watch'] = follow.summary()
            if getattr(self, '_mtc', None) is not None:
                rec['mtc_stages'] = list(self._mtc.audit)
            if point is not None:
                rec['point_plans'] = list(point.audit)
            res.outcome = outcome
            res.status = derive_status('PLACE', outcome)
            res.error_code = error
            res.motion_error_code = motion_err
            res.detail = detail
            res.evidence_id = evidence
            rec.update(outcome=str(outcome), error_code=int(error),
                       motion_error_code=int(motion_err), detail=detail,
                       released=bool(res.released),
                       status=int(res.status),
                       elapsed_ms=int((time.monotonic() - t0) * 1000))
            self._log.write(rec)
            if outcome == R.OUTCOME_SUCCEEDED:
                goal_handle.succeed()
            elif outcome == R.OUTCOME_CANCELED:
                goal_handle.canceled()
            else:
                goal_handle.abort()
            return res

        # ---------- admission ----------
        if not self._admission.acquire(blocking=False):
            return finish(R.OUTCOME_FAILED, R.ERR_RESOURCE_BUSY,
                          'another place goal is active')
        try:
            point = getattr(self, '_point', None)
            if point is not None:
                point.audit = []
            # ---------- VALIDATING ----------
            self._feedback(goal_handle, 'VALIDATING', t0)
            profile = goal.motion_profile_id or self._default_profile
            if not goal.object_name:
                return finish(R.OUTCOME_FAILED, R.ERR_INVALID_GOAL,
                              'object_name is empty')
            if profile not in self._profiles:
                return finish(R.OUTCOME_FAILED, R.ERR_INVALID_GOAL,
                              'motion_profile_id %r not in whitelist %s'
                              % (profile, self._profiles))
            consistent, reason = self._backend_consistent()
            if not consistent:
                return finish(R.OUTCOME_FAILED, R.ERR_INTERNAL, reason)
            frame = goal.place_pose.header.frame_id or 'world'
            if frame != 'world':
                return finish(R.OUTCOME_FAILED, R.ERR_INVALID_GOAL,
                              'place_pose frame must be world (got %r)' % frame)
            pp = goal.place_pose.pose.position
            place_pos = [pp.x, pp.y, pp.z]
            if not valid_position(place_pos):
                return finish(R.OUTCOME_FAILED, R.ERR_INVALID_GOAL,
                              'place_pose position must be finite')

            # carried check (planning scene is the source of truth for carries)
            carried, err = self._scene.is_attached(goal.object_name)
            if carried is not True:
                return finish(R.OUTCOME_FAILED, R.ERR_NOT_CARRIED,
                              'object %r is not attached to the arm: %s'
                              % (goal.object_name, err or 'not in attached state'))

            if getattr(self, '_carry_backend', 'teleport') == 'detachable_joint':
                follow = SnapshotWatch(self._carry_query, QueryCarry, goal.object_name)
                if not follow.start():
                    return finish(R.OUTCOME_FAILED, R.ERR_INTERNAL,
                                  follow_failure_detail(follow.problem()))

            cancel_requested = lambda: (goal_handle.is_cancel_requested or
                                        (follow is not None and bool(follow.problem())))  # noqa: E731

            # ---------- APPROACHING ----------
            self._feedback(goal_handle, 'APPROACHING', t0)
            # Servo backends keep a world-vertical carry offset. A fixed joint
            # instead preserves the measured link-relative attachment.
            box_target_z = place_pos[2] + self._clearance
            ee_z = box_target_z + self._carry
            hover = [pp.x, pp.y, ee_z + self._hover]
            descend = [pp.x, pp.y, ee_z]
            retreat = [pp.x, pp.y, ee_z + self._retreat]
            mtc = getattr(self, '_mtc', None)
            joint_targets = self._carry_backend == 'detachable_joint'
            legacy_point = joint_targets and mtc is None
            if joint_targets:
                hover = [pp.x, pp.y, box_target_z + self._hover]
                descend = [pp.x, pp.y, box_target_z]
                retreat = [pp.x, pp.y, box_target_z + self._retreat]
            if not all(valid_position(p) for p in (hover, descend, retreat)):
                return finish(R.OUTCOME_FAILED, R.ERR_INVALID_GOAL,
                              'nonfinite motion target; carry held')
            rec['skill_backend'] = 'mtc' if mtc is not None else 'legacy'
            rec['planning_target_reference'] = 'attached_box_center' if joint_targets else 'end_effector_link'
            if mtc is not None:
                planning_object, planning_quat = place_pos, None
                if joint_targets:
                    sampled, error = sample_gz_pose(goal.object_name, max_age_s=.5)
                    if not valid_sample(sampled):
                        return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                                      'attached object sample unavailable before planning: %s' % error)
                    planning_object, planning_quat = sampled
                    rec['planning_object_pose'] = list(planning_object) + list(planning_quat)
                planned, message = mtc.prepare('PLACE', goal.object_name, planning_object,
                    [hover, descend, retreat], profile, self._deadline,
                    attached_object_targets=joint_targets, object_orientation=planning_quat)
                rec['planning_detail'] = message
                if follow is not None and follow.problem():
                    return finish(R.OUTCOME_FAILED, R.ERR_INTERNAL,
                                  follow_failure_detail(follow.problem()))
                if not planned:
                    return finish(R.OUTCOME_FAILED, R.ERR_MOTION_FAILED,
                                  'MTC planning failed before execution: ' + message)
            mres, merr_code, detail = self._motion(hover, profile, rid + '-hover',
                cancel_check=cancel_requested, **({'target_object': goal.object_name} if legacy_point else {}))
            if follow is not None and follow.problem():
                return finish(R.OUTCOME_FAILED, R.ERR_INTERNAL,
                              follow_failure_detail(follow.problem(), mres, motion_may_be_active=True),
                              motion_err=merr_code)
            if mres is None or int(mres.outcome) != R.OUTCOME_SUCCEEDED:
                if goal_handle.is_cancel_requested:
                    return finish(R.OUTCOME_CANCELED, R.ERR_CANCELED,
                                  'canceled during hover (motion stopped; box '
                                  'still carried)')
                return finish(R.OUTCOME_FAILED, R.ERR_MOTION_FAILED,
                              'hover motion failed: %s' % detail,
                              motion_err=merr_code)
            mres, merr_code, detail = self._motion(descend, profile, rid + '-descend',
                cancel_check=cancel_requested, **({'target_object': goal.object_name} if legacy_point else {}))
            if follow is not None and follow.problem():
                return finish(R.OUTCOME_FAILED, R.ERR_INTERNAL,
                              follow_failure_detail(follow.problem(), mres, motion_may_be_active=True),
                              motion_err=merr_code)
            if mres is None or int(mres.outcome) != R.OUTCOME_SUCCEEDED:
                if goal_handle.is_cancel_requested:
                    return finish(R.OUTCOME_CANCELED, R.ERR_CANCELED,
                                  'canceled during descend (motion stopped; box '
                                  'still carried)')
                return finish(R.OUTCOME_FAILED, R.ERR_MOTION_FAILED,
                              'descend motion failed: %s' % detail,
                              motion_err=merr_code)

            # ---------- RELEASING ----------
            if goal_handle.is_cancel_requested:
                return finish(R.OUTCOME_CANCELED, R.ERR_CANCELED,
                              'canceled before RELEASING (box still carried)')
            if legacy_point:
                if not getattr(mres, 'has_reached_pose', False):
                    return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                                  'measured end-effector pose absent before retreat planning; carry held')
                ee = mres.reached_pose.pose.position
                retreat = [ee.x, ee.y, ee.z + self._retreat]
                if not all(math.isfinite(value) for value in retreat):
                    return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                                  'nonfinite measured retreat target; carry held')
            # Wait for the service before sampling, not after a good pose goes stale.
            if not self._carry_release.wait_for_service(timeout_sec=5.0):
                return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                              'carry release service unavailable; object remains attached')
            if goal_handle.is_cancel_requested:
                return finish(R.OUTCOME_CANCELED, R.ERR_CANCELED,
                              'canceled before release sample; carry held')
            sampled, error = sample_gz_pose(
                goal.object_name, max_age_s=.5, after_monotonic=time.monotonic())
            if not valid_sample(sampled):
                return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                              'pre-release physical observation unavailable; carry held: %s'
                              % (error or 'invalid pose'))
            release_pos, release_quat = sampled
            rec['object_before_release'] = list(release_pos) + list(release_quat)
            if joint_targets:
                rec['release_target_error_m'] = math.dist(sampled[0], descend)
                if not math.isfinite(rec['release_target_error_m']) or rec['release_target_error_m'] > self._tol:
                    return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                                  'attached object outside unchanged place tolerance before release; carry held')
                # Position alone is not enough: a tilted box tips over after
                # release (issue #121). Refuse before detach so no drift is
                # produced and no success can be claimed. Disabled unless the
                # profile declares the same level contract the solver targets.
                rec['release_tilt_deg'] = None
                try:
                    rec['release_tilt_deg'] = tilt_deg(release_quat)
                except (ValueError, TypeError, ZeroDivisionError, OverflowError):
                    pass
                if self._max_release_tilt >= 0.0:
                    attitude_ok, attitude_detail = attitude_gate(
                        release_quat, self._max_release_tilt)
                    rec['release_attitude'] = attitude_detail
                    if not attitude_ok:
                        return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                                      'attached object attitude rejected before release; '
                                      'carry held: %s' % attitude_detail)
            if follow is not None:
                if not follow.confirm_now():
                    return finish(R.OUTCOME_FAILED, R.ERR_INTERNAL,
                                  follow_failure_detail(follow.problem(), mres, motion_may_be_active=True))
                if not follow.close():
                    return finish(R.OUTCOME_FAILED, R.ERR_INTERNAL,
                                  follow_failure_detail(follow.problem(), mres, motion_may_be_active=True))
                rec['joint_follow_watch'] = follow.summary()
                follow = None  # Release is intentional; no later motion is carrying the box.
            self._feedback(goal_handle, 'RELEASING', t0)
            # release: stop the carry servo first, then free the planning scene
            if goal_handle.is_cancel_requested:
                return finish(R.OUTCOME_CANCELED, R.ERR_CANCELED,
                              'canceled before release request; carry held')
            release_future = self._carry_release.call_async(Trigger.Request())
            if wait_future(release_future, 5.0) != 'done':
                return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                              'carry release acknowledgement timed out')
            release = release_future.result()
            if getattr(release, 'success', None) is not True:
                return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                              'carry release failed: %s' % getattr(release, 'message', 'missing acknowledgement'))
            rec['carry_release_confirmed'] = True
            sok, serr = self._scene.detach_to_world(
                goal.object_name, release_pos, self._size, orientation=release_quat)
            if sok is not True:
                return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                              'planning-scene detach failed: %s' % serr)
            rec['scene_detach_confirmed'] = True
            gres, gerr = self._gripper.command(self._gripper_open, require_succeeded=True)
            open_state = receipt_fields(gres)
            aperture = release_aperture_verdict(
                open_state, self._gripper_open, self._release_aperture_tolerance_m,
                calibrated_m=self._gripper_open_reference, closed_m=self._gripper_closed)
            rec['gripper_open'] = open_state
            rec['gripper_open_error'] = gerr
            rec['release_aperture'] = aperture
            rec['release_evidence'] = 'controller_receipt'
            rec['retreat_completed'] = False
            if gerr is None and aperture['ok']:
                res.released = True
            # Even a failed opening can leave the object at its destination.
            # Record independent drop evidence before reporting a blocked
            # retreat. Never turn a good box pose into actuator success.

            # ---------- VERIFYING (internal, ground truth) ----------
            self._feedback(goal_handle, 'VERIFYING', t0)
            if interruptible_sleep(self._settle, cancel_requested):
                return finish(R.OUTCOME_CANCELED, R.ERR_CANCELED,
                              'canceled during settle (carry release acknowledged)')
            sampled, err = sample_gz_pose(goal.object_name, after_monotonic=time.monotonic())
            if goal_handle.is_cancel_requested:
                return finish(R.OUTCOME_CANCELED, R.ERR_CANCELED,
                              'canceled after settle (carry release acknowledged)')
            if not valid_sample(sampled):
                return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                              'post-drop observe failed: %s' % (err or 'invalid pose'))
            box_after, box_quat = sampled
            drop_err = math.dist(box_after, place_pos)
            if not math.isfinite(drop_err):
                return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                              'nonfinite drop error; refusing retreat')
            res.object_pose_after = pose_msg(box_after, box_quat)
            rec['box_after'] = box_after
            rec['place_error_m'] = drop_err
            rec['object_at_target'] = drop_err <= self._tol
            # The released object may settle at a different pose. Keep that
            # measured orientation for subsequent plans and re-grasps.
            sok, serr = self._scene.add_box(
                goal.object_name, box_after, self._size, orientation=box_quat)
            if sok is not True:
                return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                              'post-drop scene refresh failed (object released): %s' % serr)
            if not res.released:
                return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                              'opening unconfirmed; no retreat: %s; observed drop error %.4fm'
                              % (gerr or aperture['detail'], drop_err))

            # ---------- RETREATING ----------
            self._feedback(goal_handle, 'RETREATING', t0)
            mres, merr_code, detail = self._motion(retreat, profile, rid + '-retreat',
                                                   cancel_check=cancel_requested)
            if mres is None or int(mres.outcome) != R.OUTCOME_SUCCEEDED:
                if goal_handle.is_cancel_requested:
                    return finish(R.OUTCOME_CANCELED, R.ERR_CANCELED,
                                  'canceled during retreat (object already '
                                  'placed at %.3fm error)' % drop_err)
                # object is already placed; report the retreat failure honestly
                return finish(R.OUTCOME_FAILED, R.ERR_MOTION_FAILED,
                              'object dropped (place_err=%.3f) but retreat failed: %s'
                              % (drop_err, detail), motion_err=merr_code)

            rec['retreat_completed'] = True
            if drop_err > self._tol:
                return finish(R.OUTCOME_FAILED, R.ERR_PLACE_FAILED,
                              'box settled %.3fm from place pose (tol %.3f)'
                              % (drop_err, self._tol))
            return finish(R.OUTCOME_SUCCEEDED, R.ERR_NONE,
                          'placed %s: drop error %.3fm' % (goal.object_name, drop_err))

        except Exception as exc:  # crash guard (issue #20): a raising execute
            # callback must become a typed FAILURE - rclpy's fallback default
            # Result has outcome=0, which reads as OUTCOME_SUCCEEDED
            return finish(R.OUTCOME_FAILED, R.ERR_INTERNAL, crash_detail(exc))
        finally:
            if follow is not None:
                follow.close()
            self._admission.release()



def main(args=None):
    rclpy.init(args=args)
    node = PlaceServer()
    ex = MultiThreadedExecutor(num_threads=6)
    ex.add_node(node)
    try:
        ex.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
