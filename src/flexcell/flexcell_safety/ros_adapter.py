"""ROS message adapters for L2. There is no ROS import here at all.

Messages are duck-typed: the adapter reads attributes from whatever object the
caller passes, so it can be unit-tested with plain fakes and imported in a
process with no rclpy installed. Any explicit ROS time conversion is done by the
caller through now_s; if that helper ever needs rclpy it must be imported INSIDE
a function, never at module scope (contract I2 / delayed import rule).

WorldState -> WorldSnapshot is a lossless view for the safety layer: only
ground-truth fields are copied. CarryState is backend belief, so it is copied
only as carry_object for diagnosis and is never treated as physical evidence
(CarryState.msg says exactly this).
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .model import ObjectState, RobotSnapshot, WorldSnapshot

RESULT_FIELDS = {
    'observe': ('outcome', 'error_code', 'status', 'evidence_id', 'detail', 'elapsed_ms'),
    'pick_object': ('outcome', 'error_code', 'status', 'motion_error_code',
                    'object_pose_before', 'object_pose_after', 'grasp_attached',
                    'evidence_id', 'detail'),
    'place_object': ('outcome', 'error_code', 'status', 'motion_error_code',
                     'object_pose_after', 'released', 'evidence_id', 'detail'),
    'verify_object': ('outcome', 'error_code', 'status', 'verified', 'measured_pose',
                      'has_measured_pose', 'position_error_m', 'evidence_id', 'detail'),
    'move_to_pose': ('outcome', 'error_code', 'status', 'moveit_error_code',
                     'controller_error_code', 'reached_pose', 'has_reached_pose',
                     'position_error_m', 'orientation_error_rad', 'orientation_enforced',
                     'world_revision_before', 'world_revision_after',
                     'execution_started', 'preempted', 'stop_confirmed',
                     'evidence_id', 'detail'),
}


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    return getattr(obj, name, default)


def _number(value: Any, field: str, default: float = 0.0) -> float:
    if value is None or value == '':
        return float(default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('%s must be a finite number, got %r' % (field, value))
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('%s must be finite, got %r' % (field, value))
    return result


def stamp_to_seconds(stamp: Any) -> float | None:
    """Convert a builtin_interfaces/Time-like stamp to seconds without ROS.

    Accepts a float, a (sec, nanosec) sequence, an object with sec/nanosec, or
    an rclpy Time with a to_msg() method (resolved by duck typing, no import).
    """
    if stamp is None:
        return None
    if isinstance(stamp, bool):
        raise ValueError('a timestamp cannot be a bool')
    if isinstance(stamp, (int, float)):
        return _number(stamp, 'stamp')
    to_msg = getattr(stamp, 'to_msg', None)
    if callable(to_msg):
        return stamp_to_seconds(to_msg())
    sec = getattr(stamp, 'sec', None)
    nanosec = getattr(stamp, 'nanosec', None)
    if sec is None and isinstance(stamp, (list, tuple)) and len(stamp) == 2:
        sec, nanosec = stamp
    if sec is None:
        raise ValueError('cannot read sec/nanosec from stamp %r' % (stamp,))
    return _number(sec, 'stamp.sec') + _number(nanosec, 'stamp.nanosec') * 1e-9


def age_from_stamp(stamp: Any, now_s: float) -> float:
    """Age of a stamped message relative to a caller-supplied monotonic clock."""
    seconds = stamp_to_seconds(stamp)
    if seconds is None:
        raise ValueError('cannot determine message age: stamp is missing')
    return max(0.0, _number(now_s, 'now_s') - seconds)


def pose_to_tuple(pose: Any) -> tuple[float, float, float, float, float, float, float]:
    """geometry_msgs/Pose-like -> (x,y,z,qx,qy,qz,qw) for ObjectState/RobotSnapshot."""
    position = _field(pose, 'position')
    orientation = _field(pose, 'orientation')
    return (
        _number(_field(position, 'x'), 'pose.position.x'),
        _number(_field(position, 'y'), 'pose.position.y'),
        _number(_field(position, 'z'), 'pose.position.z'),
        _number(_field(orientation, 'x', 0.0), 'pose.orientation.x'),
        _number(_field(orientation, 'y', 0.0), 'pose.orientation.y'),
        _number(_field(orientation, 'z', 0.0), 'pose.orientation.z'),
        _number(_field(orientation, 'w', 1.0), 'pose.orientation.w'),
    )


def _size_tuple(value: Any, field: str) -> tuple[float, float, float]:
    if value is None or value == '':
        return (0.0, 0.0, 0.0)
    if isinstance(value, Mapping):
        value = (value.get('x'), value.get('y'), value.get('z'))
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError('%s must be a 3-vector, got %r' % (field, value))
    return tuple(_number(v, '%s[%d]' % (field, i)) for i, v in enumerate(value))


def object_state_from_msg(msg: Any, *, object_sizes: Mapping[str, Any] | None = None) -> ObjectState:
    """WorldObject.msg -> ObjectState. The pose is ground truth from Gazebo."""
    name = _field(msg, 'name')
    if not isinstance(name, str) or not name:
        raise ValueError('WorldObject.name must be a non-empty string, got %r' % (name,))
    sizes = object_sizes or {}
    size = _size_tuple(_field(msg, 'size'), 'WorldObject.size')
    if size == (0.0, 0.0, 0.0) and name in sizes:
        size = _size_tuple(sizes[name], 'layout object size for %s' % name)
    pose_age = _number(_field(msg, 'pose_age_s', 0.0), 'WorldObject.pose_age_s')
    if pose_age < 0.0:
        raise ValueError('WorldObject.pose_age_s must be non-negative, got %r' % pose_age)
    return ObjectState(
        name=name,
        pose=pose_to_tuple(_field(msg, 'pose')),
        size=size,
        available=bool(_field(msg, 'available', False)),
        klass=str(_field(msg, 'klass', 'box') or 'box'),
        pose_age_s=pose_age,
    )


def robot_from_msg(msg: Any) -> RobotSnapshot | None:
    """RobotStateSummary.msg -> RobotSnapshot, or None when the summary is empty."""
    if msg is None:
        return None
    names = tuple(str(n) for n in (_field(msg, 'joint_names', ()) or ()))
    positions = tuple(_number(v, 'RobotStateSummary.positions[%d]' % i)
                      for i, v in enumerate(_field(msg, 'positions', ()) or ()))
    if len(names) != len(positions):
        raise ValueError('joint_names and positions have different lengths: %d vs %d'
                         % (len(names), len(positions)))
    frame = str(_field(msg, 'ee_frame', 'link5') or 'link5')
    return RobotSnapshot(
        joint_names=names,
        positions=positions,
        ee_pose=pose_to_tuple(_field(msg, 'ee_pose')),
        ee_frame=frame,
        gripper_position=_number(_field(msg, 'gripper_position', 0.0), 'gripper_position'),
        has_gripper_state=bool(_field(msg, 'has_gripper_state', False)),
    )


def world_state_to_snapshot(msg: Any, *, now_s: float | None = None,
                            age_s: float | None = None,
                            object_sizes: Mapping[str, Any] | None = None) -> WorldSnapshot:
    """WorldState.msg -> WorldSnapshot.

    age_s is the age at the moment the decision is taken. Pass it explicitly if
    the caller already measured it; otherwise pass now_s on the same monotonic
    clock as header.stamp. If neither is available this raises instead of
    pretending the snapshot is fresh.
    """
    version = _field(msg, 'schema_version', '')
    if version and not str(version).startswith('2'):
        raise ValueError('unsupported WorldState schema_version %r (expected 2.x)' % version)
    if age_s is not None:
        age = _number(age_s, 'age_s')
        if age < 0.0:
            raise ValueError('age_s must be non-negative, got %r' % age_s)
    elif now_s is not None:
        age = age_from_stamp(_field(_field(msg, 'header'), 'stamp'), now_s)
    else:
        raise ValueError('cannot determine snapshot age: pass age_s or now_s')

    raw_objects = _field(msg, 'objects', ()) or ()
    objects: dict[str, ObjectState] = {}
    for raw in raw_objects:
        obj = object_state_from_msg(raw, object_sizes=object_sizes)
        objects[obj.name] = obj

    carry = _field(msg, 'carry')
    carry_object = None
    if carry is not None and bool(_field(carry, 'engaged', False)):
        candidate = _field(carry, 'object_id')
        carry_object = str(candidate) if candidate else None

    source = str(_field(msg, 'source', 'SIMULATION_GROUND_TRUTH') or 'SIMULATION_GROUND_TRUTH')
    return WorldSnapshot(
        revision=int(_field(msg, 'revision', 0)),
        age_s=age,
        objects=objects,
        robot=robot_from_msg(_field(msg, 'robot')),
        carry_object=carry_object,
        source=source,
    )


def _plain(value: Any) -> Any:
    """ROS scalar/message -> JSON-safe plain data for CapabilityResult.data."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if hasattr(value, 'position') and hasattr(value, 'orientation'):
        return dict(zip(('x', 'y', 'z', 'qx', 'qy', 'qz', 'qw'), pose_to_tuple(value)))
    if hasattr(value, 'x') and hasattr(value, 'y') and hasattr(value, 'z'):
        return {'x': _number(_field(value, 'x'), 'x'),
                'y': _number(_field(value, 'y'), 'y'),
                'z': _number(_field(value, 'z'), 'z')}
    fields = getattr(value, 'get_fields_and_field_types', None)
    if callable(fields):
        return {name: _plain(_field(value, name)) for name in fields()}
    return str(value)


def action_result_to_data(result_msg: Any, *, action: str | None = None) -> dict[str, Any]:
    """Action Result message -> the CapabilityResult.data mapping (contract 3.1).

    Known actions use the exact field lists of their .action definitions. Other
    actions fall back to the message's own field list, if it exposes one.
    Nested messages become plain dicts; no skill verdict is upgraded here.
    """
    names = RESULT_FIELDS.get(action or '')
    if names is None:
        introspect = getattr(result_msg, 'get_fields_and_field_types', None)
        if callable(introspect):
            names = tuple(introspect())
        else:
            slots = getattr(type(result_msg), '__slots__', ())
            names = tuple(name for name in slots if not name.startswith('_'))
    data: dict[str, Any] = {}
    for name in names:
        if not hasattr(result_msg, name):
            continue
        data[name] = _plain(getattr(result_msg, name))
    return data
