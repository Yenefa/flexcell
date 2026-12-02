"""The real experiment channel: rclpy action clients for every skill.

This module is the ONLY bridge to a running FlexCell stack. rclpy and the
generated flexcell_interfaces messages are imported lazily inside the methods,
so importing the runtime/broker/test suite in a plain Python process never
needs a sourced ROS environment.

Usage (real simulation; this module never starts or stops the stack):

    source /opt/ros/jazzy/setup.bash
    export ROS_DOMAIN_ID=45 RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
    backend = RosBackend(node_name='flexcell_evo_client')
    broker = Broker(safety, backend)
    ...
    backend.close()

Ground truth: the broker must judge postconditions on a SAMPLE, not on the
skill's claim. After every action that changed the world this adapter asks
Observe for a fresh snapshot (resample_world=True) and hands it back as
world_after, so safety.verify() sees a real measurement. The broker resolves
zones and admits calls before execute() is reached; this class never decides
whether a motion is safe.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Mapping, Optional, Tuple

from flexcell_safety.model import (
    ActionRequest, ObjectState, RobotSnapshot, WorldSnapshot,
)

from .broker import BackendResult, SkillBackend
from .capabilities import ERR_BROKER_TIMEOUT, CapabilitySpec, jsonable
from .layout import Layout, load_layout

# capability -> (action message class name, default topic)
ACTION_MAP: Mapping[str, Tuple[str, str]] = {
    'observe': ('Observe', '/observe'),
    'pick': ('PickObject', '/pick_object'),
    'place': ('PlaceObject', '/place_object'),
    'verify_at': ('VerifyObject', '/verify_object'),
    'move_ee': ('MoveToPose', '/move_to_pose'),
}


def pose_dict(value) -> Optional[Dict[str, float]]:
    """geometry_msgs/Pose -> flat JSON dict (or None)."""
    if value is None:
        return None
    position = getattr(value, 'position', None)
    orientation = getattr(value, 'orientation', None)
    out: Dict[str, float] = {}
    if position is not None:
        out.update(x=float(position.x), y=float(position.y), z=float(position.z))
    if orientation is not None:
        out.update(qx=float(orientation.x), qy=float(orientation.y),
                   qz=float(orientation.z), qw=float(orientation.w))
    return out or None


ERROR_NAME_BY_CAPABILITY = {
    'pick': {1: 'ERR_INVALID_GOAL', 21: 'ERR_OBJECT_UNKNOWN',
             22: 'ERR_WORLD_STATE_UNAVAILABLE', 23: 'ERR_GRASP_FAILED',
             30: 'ERR_MOTION_FAILED', 10: 'ERR_IK_UNREACHABLE',
             41: 'ERR_RESOURCE_BUSY', 32: 'ERR_CANCELED'},
    'place': {1: 'ERR_INVALID_GOAL', 21: 'ERR_OBJECT_UNKNOWN',
              24: 'ERR_NOT_CARRIED', 25: 'ERR_PLACE_FAILED',
              30: 'ERR_MOTION_FAILED', 10: 'ERR_IK_UNREACHABLE',
              41: 'ERR_RESOURCE_BUSY', 32: 'ERR_CANCELED'},
    'move_ee': {1: 'ERR_INVALID_GOAL', 2: 'ERR_FRAME_UNAVAILABLE',
                3: 'ERR_STALE_WORLD', 4: 'ERR_RESOURCE_BUSY',
                10: 'ERR_IK_UNREACHABLE', 11: 'ERR_NO_COLLISION_FREE_PLAN',
                12: 'ERR_PLANNING_TIMEOUT', 20: 'ERR_CONTROLLER_REJECTED',
                21: 'ERR_EXECUTION_FAILED', 22: 'ERR_EXECUTION_TIMEOUT',
                30: 'ERR_POSE_NOT_REACHED', 31: 'ERR_STATE_UNAVAILABLE',
                32: 'ERR_CANCELED', 33: 'ERR_STATE_UNKNOWN'},
    'verify_at': {1: 'ERR_INVALID_GOAL', 21: 'ERR_OBJECT_UNKNOWN',
                  22: 'ERR_WORLD_STATE_UNAVAILABLE', 2: 'ERR_INTERNAL',
                  32: 'ERR_CANCELED'},
    'observe': {2: 'ERR_INTERNAL', 3: 'ERR_WORLD_STATE_UNAVAILABLE',
                32: 'ERR_CANCELED'},
}


def error_name_for(capability: str, code: int) -> str:
    """Map an action's numeric error_code to its published taxonomy name.

    The flexcell action interfaces carry only a uint16 error_code; the name has
    to come from the same table the skills use, otherwise every failure reaches
    the diagnosis stage as ERR_NONE and gets classified as a program bug.
    """
    if not code:
        return 'ERR_NONE'
    return ERROR_NAME_BY_CAPABILITY.get(capability, {}).get(int(code),
                                                           'ERR_UNMAPPED_%d' % int(code))


class RosBackend(SkillBackend):
    """Action client adapter; all ROS imports happen on first execute()."""

    #: Lead's in-place edit: the safety layer reads the backend kind from the
    #: request; this adapter drives the simulated stack, so it must report 'sim'.
    #: The adapter identity is kept separately for the evidence record.
    backend_name = 'sim'
    adapter_name = 'ros'
    hardware = False

    def __init__(self, node_name: str = 'flexcell_evo_client', *,
                 namespace: str = '', wait_timeout_s: float = 90.0,
                 server_timeout_s: float = 5.0, spin_s: float = 0.05,
                 resample_world: bool = True,
                 resample_timeout_s: float = 15.0,
                 world_ttl_s: float = 1.0,
                 enforce_world_revision: bool = False,
                 snapshot_timeout_s: float = 10.0,
                 layout: Optional[Layout] = None):
        self.node_name = node_name
        self.namespace = namespace
        self.wait_timeout_s = float(wait_timeout_s)
        self.server_timeout_s = float(server_timeout_s)
        self.spin_s = float(spin_s)
        self.resample_world = bool(resample_world)
        self.resample_timeout_s = float(resample_timeout_s)
        self.world_ttl_s = float(world_ttl_s)
        self.enforce_world_revision = bool(enforce_world_revision)  # MoveToPose gate is disabled in Day-2 config; safety layer owns freshness
        self.snapshot_timeout_s = float(snapshot_timeout_s)
        self.layout = layout or load_layout()
        self._rclpy = None
        self._node = None
        self._owns_context = False
        self._clients: Dict[str, Any] = {}
        self._last_world: Optional[WorldSnapshot] = None
        self._last_world_wall_s: float = 0.0
        self.last_result_data: Dict[str, object] = {}
        self.last_error: str = ''
        self.samples: int = 0
        self._warned_s: float = 0.0

    # -- lifecycle -------------------------------------------------------
    def _ensure_node(self):
        if self._node is not None:
            return self._node
        try:
            # Import both symbols locally: 'import rclpy' alone does not
            # guarantee the rclpy.node submodule attribute exists, and this
            # must work in any process order (driver inits rclpy before us).
            import rclpy
            from rclpy.node import Node
        except ImportError as exc:
            raise RuntimeError(
                'RosBackend needs a sourced ROS 2 environment: '
                'source /opt/ros/jazzy/setup.bash before running the driver'
            ) from exc
        self._rclpy = rclpy
        self._node_class = Node
        if not rclpy.ok():
            rclpy.init(args=None)
            self._owns_context = True
        self._node = Node(self.node_name)
        return self._node

    def close(self) -> None:
        """Release the node and, only if we created it, the rclpy context."""
        if self._node is not None and self._rclpy is not None:
            try:
                self._node.destroy_node()
            except Exception:
                pass
        self._node = None
        self._clients.clear()
        if self._owns_context and self._rclpy is not None:
            try:
                if self._rclpy.ok():
                    self._rclpy.shutdown()
            except Exception:
                pass
        self._owns_context = False

    def __enter__(self) -> 'RosBackend':
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def snapshot(self) -> Optional[WorldSnapshot]:
        """Ground truth for the broker's admit()/verify() checks.

        The broker asks for a snapshot before admitting every call, so this
        method must be able to *produce* one: on the first call (or when the
        cached sample is older than world_ttl_s) it sends an /observe goal and
        caches the WorldState. Without this the first observe capability would
        deadlock against the safety layer's freshness/sim_only checks, which
        correctly refuse to admit anything without a world snapshot.
        """
        fresh = (self._last_world is not None
                 and (time.monotonic() - self._last_world_wall_s) <= self.world_ttl_s)
        if fresh:
            return self._last_world
        try:
            self._ensure_node()
        except Exception as exc:
            self._report('snapshot: cannot create a ROS node: %s: %s'
                         % (type(exc).__name__, exc))
            return self._last_world
        sample = self._sample_world(self.snapshot_timeout_s)
        if sample is None:
            self._report('snapshot: /observe produced no WorldState')
        return sample if sample is not None else self._last_world

    def _report(self, message: str) -> None:
        """Surface a data-source failure on stderr (rate limited, never silent).

        The broker must fail closed (returning None is the safe answer), but a
        silent None is what makes an integration failure invisible, so say it
        out loud once every few seconds.
        """
        self.last_error = message
        now = time.monotonic()
        if now - self._warned_s < 5.0:
            return
        self._warned_s = now
        try:
            import sys
            sys.stderr.write('[RosBackend] ' + message + chr(10))
            sys.stderr.flush()
        except Exception:
            pass

    def _now_s(self) -> float:
        try:
            return float(self._node.get_clock().now().nanoseconds) * 1e-9
        except Exception:
            return time.monotonic()

    # -- action plumbing -------------------------------------------------
    @staticmethod
    def _action_types():
        from flexcell_interfaces.action import (  # generated, lazy
            MoveToPose, Observe, PickObject, PlaceObject, VerifyObject,
        )
        return dict(Observe=Observe, PickObject=PickObject, PlaceObject=PlaceObject,
                    VerifyObject=VerifyObject, MoveToPose=MoveToPose)

    def _client(self, action_type, topic: str):
        """An rclpy ActionClient (create_client() would build a SERVICE client)."""
        if topic in self._clients:
            return self._clients[topic]
        from rclpy.action import ActionClient  # lazy, like every ROS import
        client = ActionClient(self._node, action_type, topic)
        self._clients[topic] = client
        return client

    def _spin_until(self, predicate, timeout_s: float) -> bool:
        deadline = time.monotonic() + max(0.0, timeout_s)
        while time.monotonic() < deadline:
            self._rclpy.spin_once(self._node, timeout_sec=self.spin_s)
            if predicate():
                return True
        return False

    def _send_goal(self, action_type, topic: str, goal, timeout_s: float):
        """Send one goal; return (ok, result_message, detail)."""
        client = self._client(action_type, topic)
        if not client.wait_for_server(timeout_sec=min(self.server_timeout_s, timeout_s)):
            return False, None, 'action server %s unavailable' % topic
        goal_future = client.send_goal_async(goal)
        if not self._spin_until(lambda: goal_future.done(),
                                min(timeout_s, self.wait_timeout_s)):
            return False, None, 'goal was not accepted in time'
        handle = goal_future.result()
        if not getattr(handle, 'accepted', False):
            return False, None, 'goal rejected by the action server'
        result_future = handle.get_result_async()
        if not self._spin_until(lambda: result_future.done(), timeout_s):
            return False, None, 'action did not finish in time'
        return True, result_future.result().result, ''

    @staticmethod
    def _fill_pose(target, values) -> None:
        target.position.x, target.position.y, target.position.z = values[:3]
        target.orientation.x, target.orientation.y = values[3], values[4]
        target.orientation.z, target.orientation.w = values[5], values[6]

    def _goal_message(self, spec: CapabilitySpec, request: ActionRequest, goal_type):
        from geometry_msgs.msg import PoseStamped  # noqa: F401 (validates the env)

        resolved = request.resolved
        goal = goal_type()
        fields: Dict[str, object] = {
            'request_id': request.request_id,
            'object_name': str(resolved.get('object_name', '')),
            'deadline_ms': int(resolved.get('deadline_ms', 0) or 0),
            'motion_profile_id': str(resolved.get('profile', 'demo_slow')),
            'profile': str(resolved.get('profile', 'demo_slow')),
            'expected_world_revision': (self._last_world.revision if (self.enforce_world_revision and self._last_world is not None) else 0),
            'refresh': spec.name == 'observe',
            'max_age_s': 0.0,
            'position_tolerance_m': float(resolved.get('position_tolerance_m', 0.05)),
        }
        for key, value in fields.items():
            if hasattr(goal, key):
                setattr(goal, key, value)

        if spec.name == 'place' and resolved.get('place_pose') is not None:
            target = getattr(goal, 'place_pose', None)
            if target is not None:
                if hasattr(target, 'header'):
                    target.header.frame_id = 'world'
                self._fill_pose(target.pose if hasattr(target, 'pose') else target,
                                resolved['place_pose'])
        elif spec.name == 'verify_at' and resolved.get('expected_pose') is not None:
            target = getattr(goal, 'expected_pose', None)
            if target is not None:
                self._fill_pose(target, resolved['expected_pose'])
        elif spec.name == 'move_ee':
            values = [float(resolved[k]) for k in
                      ('x', 'y', 'z', 'qx', 'qy', 'qz', 'qw')]
            target = getattr(goal, 'target', None)
            if target is not None:
                if hasattr(target, 'header'):
                    target.header.frame_id = 'world'
                self._fill_pose(target.pose if hasattr(target, 'pose') else target, values)
        return goal

    # -- ground truth ----------------------------------------------------
    def _world_from_message(self, message) -> Optional[WorldSnapshot]:
        """WorldState -> frozen model snapshot, with an honest age in seconds."""
        if message is None:
            return None
        objects: Dict[str, ObjectState] = {}
        for item in getattr(message, 'objects', ()) or ():
            name = str(getattr(item, 'name', ''))
            if not name:
                continue
            pose = pose_dict(getattr(item, 'pose', None)) or {}
            values = (float(pose.get('x', 0.0)), float(pose.get('y', 0.0)),
                      float(pose.get('z', 0.0)), float(pose.get('qx', 0.0)),
                      float(pose.get('qy', 0.0)), float(pose.get('qz', 0.0)),
                      float(pose.get('qw', 1.0)))
            raw_size = getattr(item, 'size', None)
            if raw_size is None or len(raw_size) == 0:  # float64[3] is a numpy array
                raw_size = (0.035, 0.035, 0.035)
            size = tuple(float(v) for v in list(raw_size)[:3])
            objects[name] = ObjectState(
                name=name, pose=values, size=size,
                available=bool(getattr(item, 'available', True)),
                klass=str(getattr(item, 'klass', 'box') or 'box'),
                pose_age_s=float(getattr(item, 'pose_age_s', 0.0) or 0.0))
        carry_object = None
        carry = getattr(message, 'carry', None)
        if carry is not None and bool(getattr(carry, 'carrying', False)):
            carry_object = getattr(carry, 'object_name', None) or None
        age_s = self._age_of(message)
        self._last_world_wall_s = time.monotonic()
        return WorldSnapshot(revision=int(getattr(message, 'revision', 0) or 0),
                             age_s=age_s, objects=objects,
                             robot=self._robot_from_message(
                                 getattr(message, 'robot', None)),
                             carry_object=carry_object,
                             source=str(getattr(message, 'source',
                                                'ROS_WORLD_STATE') or 'ROS_WORLD_STATE'))

    @staticmethod
    def _robot_from_message(summary) -> Optional[RobotSnapshot]:
        """RobotStateSummary -> frozen RobotSnapshot (joint limits need it)."""
        if summary is None:
            return None
        ee = pose_dict(getattr(summary, 'ee_pose', None)) or {}
        ee_pose = (float(ee.get('x', 0.0)), float(ee.get('y', 0.0)),
                   float(ee.get('z', 0.0)), float(ee.get('qx', 0.0)),
                   float(ee.get('qy', 0.0)), float(ee.get('qz', 0.0)),
                   float(ee.get('qw', 1.0)))
        names = tuple(str(n) for n in (getattr(summary, 'joint_names', ()) or ()))
        positions = tuple(float(v) for v in (getattr(summary, 'positions', ()) or ()))
        return RobotSnapshot(
            joint_names=names, positions=positions, ee_pose=ee_pose,
            ee_frame=str(getattr(summary, 'ee_frame', 'link5') or 'link5'),
            gripper_position=float(getattr(summary, 'gripper_position', 0.0) or 0.0),
            has_gripper_state=bool(getattr(summary, 'has_gripper_state', False)))

    def _age_of(self, message) -> float:
        """How old this sample is, in seconds, without trusting a foreign clock.

        The Observe result carries a header stamp in SIMULATION time (Gazebo
        /clock) while this node may run on system time, so a raw subtraction
        can invent an age of years and make the safety layer reject a perfectly
        fresh snapshot. Strategy: take the largest per-object pose_age_s (the
        perception delay the server itself reports) and only add a
        header-stamp difference when the two clocks plausibly agree. Anything
        suspicious is ignored rather than reported as ancient.
        """
        ages = [float(getattr(item, 'pose_age_s', 0.0) or 0.0)
                for item in (getattr(message, 'objects', ()) or ())]
        age = max(ages) if ages else 0.0
        header = getattr(message, 'header', None)
        stamp = getattr(header, 'stamp', None)
        if stamp is not None:
            try:
                stamp_s = float(stamp.sec) + float(stamp.nanosec) * 1e-9
                delta = self._now_s() - stamp_s
                if 0.0 <= delta < 60.0:
                    age = max(age, delta)
            except Exception:
                pass
        return max(0.0, age)

    def _sample_world(self, timeout_s: float) -> Optional[WorldSnapshot]:
        """Ask Observe for a fresh ground-truth sample after a world change."""
        try:
            action_type = self._action_types()['Observe']
            goal = action_type.Goal()
            for key, value in (('refresh', True), ('max_age_s', 0.0)):
                if hasattr(goal, key):
                    setattr(goal, key, value)
            ok, result, detail = self._send_goal(
                action_type, self.namespace + '/observe', goal, timeout_s)
        except Exception as exc:
            self._report('sample: /observe raised %s: %s'
                         % (type(exc).__name__, exc))
            return None
        if not ok or result is None:
            self._report('sample: /observe failed: %s' % (detail or 'unknown'))
            return None
        world = self._world_from_message(getattr(result, 'world_state', None))
        if world is not None:
            self._last_world = world
            self.samples += 1
        return world

    # -- payload ---------------------------------------------------------
    def _result_payload(self, result) -> Dict[str, object]:
        """Keep raw skill fields for the evidence chain and for diagnosis."""
        payload: Dict[str, object] = {}
        for name in ('outcome', 'error_code', 'status', 'error_name', 'verified',
                     'position_error_m', 'orientation_error_rad', 'execution_started',
                     'evidence_id', 'detail', 'grasp_attached', 'released',
                     'has_reached_pose', 'motion_error_code', 'world_revision_before',
                     'world_revision_after', 'preempted', 'stop_confirmed',
                     'position_tolerance_m'):
            if hasattr(result, name):
                payload[name] = jsonable(getattr(result, name))
        for name in ('object_pose_before', 'object_pose_after', 'reached_pose'):
            if hasattr(result, name):
                value = getattr(result, name)
                payload[name] = pose_dict(value.pose if hasattr(value, 'pose') else value) or {}
        if hasattr(result, 'measured_pose'):
            for name in ('object_pose_after', 'measured_pose'):
                payload[name] = pose_dict(getattr(result, 'measured_pose')) or {}
        payload['status'] = int(payload.get('status', 1) or 0)
        payload['outcome'] = int(payload.get('outcome', 0) or 0)
        payload['error_code'] = int(payload.get('error_code', 0) or 0)
        return payload

    def execute(self, spec: CapabilitySpec, request: ActionRequest, *,
                timeout_s: float) -> BackendResult:
        started = time.monotonic()
        self._ensure_node()
        if spec.name not in ACTION_MAP:
            raise ValueError('no ROS action mapping for capability %r' % spec.name)
        type_name, default_topic = ACTION_MAP[spec.name]
        topic = self.namespace + default_topic
        try:
            action_type = self._action_types()[type_name]
        except ImportError as exc:
            raise RuntimeError('ROS action messages are unavailable; '
                               'source/install the FlexCell workspace first') from exc
        goal = self._goal_message(spec, request, action_type.Goal)
        ok_goal, result, detail = self._send_goal(action_type, topic, goal, timeout_s)
        if not ok_goal or result is None:
            timed_out = 'time' in detail
            return BackendResult(ok=False, timed_out=timed_out,
                                 error_code=ERR_BROKER_TIMEOUT,
                                 error_name='ERR_BROKER_TIMEOUT',
                                 detail='%s: %s' % (spec.name, detail),
                                 elapsed_s=time.monotonic() - started)
        payload = self._result_payload(result)
        self.last_result_data = dict(payload)
        error_code = int(payload.get('error_code', 0) or 0)
        status = int(payload.get('status', 1) or 0)
        ok = error_code == 0 and status in (0, 1)
        evidence_id = str(payload.get('evidence_id', '') or
                          'ros:%s:%s' % (request.program_id, request.request_id))
        world_after = None
        if spec.name == 'observe':
            world_after = self._world_from_message(getattr(result, 'world_state', None))
            if world_after is not None:
                self._last_world = world_after
                self.samples += 1
        elif ok and self.resample_world:
            # Independent ground-truth sample for safety.verify(). Never the
            # skill's own claim about what it just did.
            remaining = max(1.0, min(self.resample_timeout_s,
                                     timeout_s - (time.monotonic() - started)))
            world_after = self._sample_world(remaining)
        return BackendResult(ok=ok, data=payload, error_code=error_code,
                             error_name=(str(payload.get('error_name') or '') or
                                          error_name_for(spec.name, error_code)),
                             execution_started=bool(payload.get('execution_started', True)),
                             elapsed_s=time.monotonic() - started,
                             detail=str(payload.get('detail', '')),
                             evidence_id=evidence_id,
                             world_after=world_after)
