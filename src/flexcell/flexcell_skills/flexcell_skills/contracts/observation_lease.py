"""Strict, optional observation leases for simulation-world PICK dispatch.

A WorldState header is in the node's ROS clock. Pose ages from ObserveServer
are host-monotonic ages at sampling time; they are not image capture times.
Never subtract a timestamp from the other clock. The measured host delay
starts before the OBSERVE call, conservatively including discovery, sampling,
receipt, policy and dispatch waits. A paused /clock cannot extend the lease.
"""
import math
from dataclasses import asdict, dataclass

_NS = 1_000_000_000
_MAX_SEC = (2**63 - 1) // _NS


class AgeFault(ValueError):
    """Reason is a bounded diagnostic, not a transport exception."""


def _seconds(value):
    # Bound before conversion: even an enormous synthetic int is inadmissible.
    return (type(value) in (int, float) and 0 <= value <= _MAX_SEC
            and math.isfinite(value))


def age_limit_ns(value):
    """The launch parameter is in seconds. Only literal zero disables checks."""
    if not _seconds(value) or (value != 0 and value < 1 / _NS):
        raise AgeFault('invalid_age_limit')
    return math.floor(value * _NS)


def pose_age_ns(value):
    if not _seconds(value):
        raise AgeFault('invalid_pose_age')
    return math.ceil(value * _NS)


@dataclass(frozen=True)
class Reading:
    monotonic_ns: int
    ros_ns: int


class TaskClock:
    """Watch each sampled clock for read failures or backwards jumps."""

    def __init__(self, read):
        self._read = read
        self.previous = None
        self.fault = None

    def sample(self):
        if self.fault:
            return None
        try:
            now = self._read()
        except Exception:  # noqa: BLE001 -- clock errors invalidate this task's lease
            self.fault = 'clock_unavailable'
            return None
        if (not isinstance(now, Reading)
                or type(now.monotonic_ns) is not int or now.monotonic_ns < 0
                or type(now.ros_ns) is not int or now.ros_ns <= 0):
            self.fault = 'invalid_clock'
        elif self.previous is not None:
            if now.monotonic_ns < self.previous.monotonic_ns:
                self.fault = 'monotonic_regressed'
            elif now.ros_ns < self.previous.ros_ns:
                self.fault = 'ros_regressed'
        if self.fault:
            return None
        self.previous = now
        return now


@dataclass(frozen=True)
class Observation:
    evidence_id: str
    request: Reading
    receipt: Reading
    ros_stamp_ns: int
    oldest_pose_ns: int

    @classmethod
    def capture(cls, world, evidence_id, clock, request):
        """Bind the unrounded native reply, not a reconstructed JSON sample."""
        receipt = clock.sample()
        if request is None or receipt is None:
            raise AgeFault(clock.fault or 'missing_clock')
        if not isinstance(evidence_id, str) or not evidence_id.strip():
            raise AgeFault('missing_observe_id')
        try:
            if (world.header.frame_id != 'world' or world.schema_version != '2.0'
                    or world.source != 'SIMULATION_GROUND_TRUTH'):
                raise AgeFault('unsupported_source_or_frame')
            stamp = world.header.stamp
            if (type(stamp.sec) is not int or not 0 <= stamp.sec < 2**31
                    or type(stamp.nanosec) is not int or not 0 <= stamp.nanosec < _NS):
                raise AgeFault('invalid_header_stamp')
            stamp_ns = stamp.sec * _NS + stamp.nanosec
            if not stamp_ns or not request.ros_ns <= stamp_ns <= receipt.ros_ns:
                raise AgeFault('stamp_outside_observe')
            names = set()
            ages = []
            for obj in world.objects:
                if (not isinstance(obj.name, str) or not obj.name.strip()
                        or obj.name in names or type(obj.available) is not bool):
                    raise AgeFault('ambiguous_objects')
                names.add(obj.name)
                if obj.available:
                    ages.append(pose_age_ns(obj.pose_age_s))
        except (AttributeError, TypeError) as exc:
            raise AgeFault('incomplete_observation') from exc
        if not ages:
            raise AgeFault('missing_pose_age')
        return cls(evidence_id, request, receipt, stamp_ns, max(ages))


class PickPermit:
    """One decision check and at most one send check on the same observation."""

    def __init__(self, observation, evidence_id, limit_ns, clock):
        self._lease = observation
        self._evidence_id = evidence_id
        self._limit = limit_ns
        self._clock = clock
        self.audit = {'limit_ns': limit_ns,
                      'observation': asdict(observation) if observation else None}
        self.reason = None
        self.authorized = False

    def _reject(self, reason):
        if not self.reason:
            self.reason = self.audit['reason'] = reason
        return False

    def _check(self, point):
        if self.reason or point in self.audit:
            return self._reject('permit_already_checked')
        obs = self._lease
        if not obs or obs.evidence_id != self._evidence_id:
            return self._reject('observation_mismatch')
        now = self._clock.sample()
        if now is None:
            return self._reject(self._clock.fault or 'missing_clock')
        elapsed = now.monotonic_ns - obs.request.monotonic_ns
        host_bound = obs.oldest_pose_ns + elapsed
        ros_age = now.ros_ns - obs.ros_stamp_ns
        self.audit[point] = dict(**asdict(now), host_bound_ns=host_bound, ros_age_ns=ros_age)
        if now.monotonic_ns < obs.receipt.monotonic_ns or now.ros_ns < obs.receipt.ros_ns:
            return self._reject('clock_before_receipt')
        if host_bound > self._limit:
            return self._reject('host_expired')
        if ros_age > self._limit:
            return self._reject('ros_expired')
        return True

    def decide(self):
        return self._check('after_policy')

    def __call__(self):
        if 'after_policy' not in self.audit:
            return self._reject('missing_policy_check')
        self.authorized = self._check('before_send')
        return self.authorized
