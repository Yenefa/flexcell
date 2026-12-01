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

from flexcell_safety.model import ActionRequest, ObjectState, WorldSnapshot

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


class RosBackend(SkillBackend):
    """Action client adapter; all ROS imports happen on first execute()."""

    backend_name = 'ros'
    hardware = False

    def __init__(self, node_name: str = 'flexcell_evo_client', *,
                 namespace: str = '', wait_timeout_s: float = 90.0,
                 server_timeout_s: float = 5.0, spin_s: float = 0.05,
                 resample_world: bool = True,
                 resample_timeout_s: float = 15.0,
                 layout: Optional[Layout] = None):
        self.node_name = node_name
        self.namespace = namespace
        self.wait_timeout_s = float(wait_timeout_s)
        self.server_timeout_s = float(server_timeout_s)
        self.spin_s = float(spin_s)
        self.resample_world = bool(resample_world)
        self.resample_timeout_s = float(resample_timeout_s)
        self.layout = layout or load_layout()
        self._rclpy = None
        self._node = None
        self._owns_context = False
        self._clients: Dict[str, Any] = {}
        self._last_world: Optional[WorldSnapshot] = None
        self._last_world_wall_s: float = 0.0
        self.last_result_data: Dict[str, object] = {}
        self.samples: int = 0

    # -- lifecycle -------------------------------------------------------
    def _ensure_node(self):
        if self._node is not None:
            return self._node
        try:
            import rclpy  # deliberately lazy; plain Python imports stay clean
        except ImportError as exc:
            raise RuntimeError(
                'RosBackend needs a sourced ROS 2 environment: '
                'source /opt/ros/jazzy/setup.bash before running the driver'
            ) from exc
        self._rclpy = rclpy
        if not rclpy.ok():
            rclpy.init(args=None)
            self._owns_context = True
        self._node = rclpy.node.Node(self.node_name)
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
        """The freshest ground-truth sample this adapter has obtained."""
        return self._last_world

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
        if topic in self._clients:
            return self._clients[topic]
        client = self._node.create_client(action_type, topic)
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
            'expected_world_revision': (self._last_world.revision
                                        if self._last_world is not None else 0),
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
            raw_size = getattr(item, 'size', None) or (0.035, 0.035, 0.035)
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
                             age_s=age_s, objects=objects, robot=None,
                             carry_object=carry_object,
                             source=str(getattr(message, 'source',
                                                'ROS_WORLD_STATE') or 'ROS_WORLD_STATE'))

    def _age_of(self, message) -> float:
        """Age of the sample: header.stamp if present, else pose_age_s, else 0."""
        header = getattr(message, 'header', None)
        stamp = getattr(header, 'stamp', None)
        if stamp is not None:
            try:
                stamp_s = float(stamp.sec) + float(stamp.nanosec) * 1e-9
                if stamp_s > 0.0:
                    return max(0.0, self._now_s() - stamp_s)
            except Exception:
                pass
        ages = [float(getattr(item, 'pose_age_s', 0.0) or 0.0)
                for item in (getattr(message, 'objects', ()) or ())]
        return max(ages) if ages else 0.0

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
        except Exception:
            return None
        if not ok or result is None:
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
                             error_name=str(payload.get('error_name', 'ERR_NONE')),
                             execution_started=bool(payload.get('execution_started', True)),
                             elapsed_s=time.monotonic() - started,
                             detail=str(payload.get('detail', '')),
                             evidence_id=evidence_id,
                             world_after=world_after)
