"""Typed errors for the WAM adapter. All are plain Python: no ROS import."""

from __future__ import annotations


class WamError(Exception):
    """Base class for every failure produced by this package."""

    code = 'ERR_WAM_GENERIC'

    def __init__(self, message: str, *, detail: object = None):
        super().__init__(message)
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict:
        return {'code': self.code, 'message': self.message, 'detail': self.detail}


class WamContractError(WamError):
    """Observation/ActionChunk violated the declared contract."""

    code = 'ERR_WAM_CONTRACT'


class WamBackendUnavailable(WamError):
    """A backend could not produce a prediction (no fake success allowed)."""

    code = 'ERR_WAM_BACKEND_UNAVAILABLE'


class WamEndpointNotConfigured(WamBackendUnavailable):
    """HttpWamBackend was constructed without an endpoint."""

    code = 'ERR_WAM_ENDPOINT_NOT_CONFIGURED'


class WamTimeout(WamBackendUnavailable):
    """Backend exceeded its wall-clock budget."""

    code = 'ERR_WAM_TIMEOUT'


class WamRejected(WamError):
    """An action must not go downstream."""

    code = 'ERR_WAM_REJECTED'


class WamProjectionRejected(WamRejected):
    """The action cannot be represented on OMX (4-DOF + gripper)."""

    code = 'ERR_WAM_PROJECTION'


class WamRpyUnsupported(WamProjectionRejected):
    """6-DoF roll/pitch/yaw was supplied; silent conversion is forbidden."""

    code = 'ERR_WAM_RPY_NOT_SUPPORTED'


class WamNonUnitQuaternion(WamProjectionRejected):
    """Quaternion was not unit length; no silent renormalisation is allowed."""

    code = 'ERR_WAM_NONUNIT_QUATERNION'


class WamOrientationUnreachable(WamProjectionRejected):
    """Non-identity orientation cannot be executed by a 4-DOF arm."""

    code = 'ERR_WAM_ORIENTATION_UNREACHABLE'


class WamOutOfReach(WamProjectionRejected):
    """Target lies beyond the declared kinematic reach."""

    code = 'ERR_WAM_UNREACHABLE'


class WamGripRequiresSkill(WamProjectionRejected):
    """Standalone gripper aperture is not an admissible capability."""

    code = 'ERR_WAM_GRIPPER_REQUIRES_SKILL'


class WamUnknownBackend(WamRejected):
    """The backend that produced the chunk is not registered with the bridge."""

    code = 'ERR_WAM_UNKNOWN_BACKEND'


class WamStale(WamRejected):
    """Observation or action chunk is older than the admitted age budget."""

    code = 'ERR_WAM_STALE'
