"""First-N AprilTag message pairing and offline consistency checks. No ROS I/O."""
import hashlib
import json
import math

from flexcell_skills.vision_geometry import observations, validate_calibration


def load_vision_json(data):
    """Reject ambiguous object keys instead of silently applying last-writer-wins."""
    def fields(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError('duplicate visual JSON key: ' + key)
            obj[key] = value
        return obj

    def finite(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError('nonfinite visual JSON number')
        return value

    return json.loads(data, object_pairs_hook=fields, parse_float=finite, parse_constant=finite)


def calibration_digest(calibration):
    """Link the capture to the parsed configuration, independent of whitespace."""
    content = json.dumps(calibration, ensure_ascii=False, allow_nan=False,
                         sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(content.encode('utf-8')).hexdigest()


def _record(value):
    """Copy message views; null invalid floats so a failed frame is still writable."""
    if isinstance(value, dict):
        return {k: _record(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_record(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _timing(stamp, received, last):
    if (type(stamp) is not int or not 0 < stamp < 2**63
            or type(received) is not int or not 0 < received < 2**63):
        return None, 'image_time_invalid'
    delta = received - stamp
    age = delta / 1_000_000_000
    if last and stamp <= last[0]:
        return age, 'nonmonotonic_image_stamp'
    if last and type(last[1]) is int and received < last[1]:
        return age, 'image_receive_clock_reset'
    if not -50_000_000 <= delta <= 1_000_000_000:
        return age, 'image_clock_mismatch_or_stale'
    return age, ''


def _same_tf(first, other):
    if first == other:
        return True
    # q and -q encode the same orientation; leave all other fields exact.
    pose = other.get('pose')
    if (not isinstance(pose, list) or len(pose) != 7
            or not all(type(x) in (int, float) for x in pose)):
        return False
    return first == {**other, 'pose': pose[:3] + [-v for v in pose[3:]]}


def _intrinsics(info):
    return tuple(info.get(k) for k in ('width', 'height', 'p', 'd')) if info else None


class CaptureWindow:
    """Keep metadata for the first N distinct images until the grace period ends.

    Metadata can arrive before its image or after the final image. Pending
    stamps are bounded separately: unrelated post-roll traffic cannot evict a
    selected frame. If the pending window overflowed, an older late image
    cannot establish absence of conflicting earlier messages, so fail closed.
    """

    def __init__(self, calibration, frames):
        validate_calibration(calibration)
        if type(frames) is not int or not 1 <= frames <= 20:
            raise ValueError('require 1..20 frames')
        self.calibration = _record(calibration)
        self.requested = frames
        self._tags = {tag['frame'] for tag in calibration['tags']}
        self._pending = {}
        self._evicted_through = 0
        self._selected = {}
        self.images = {}
        self.info_seen = False

    @property
    def full(self):
        return len(self.images) == self.requested

    def _slot(self, stamp):
        if stamp in self._selected:
            return self._selected[stamp]
        if self.full:
            return None
        slot = self._pending.setdefault(stamp, {})
        if len(self._pending) > 30:
            dropped = next(iter(self._pending))
            del self._pending[dropped]
            self._evicted_through = max(dropped, self._evicted_through)
        return slot

    def image(self, view, received_ns, payload):
        """Return True only for a newly selected frame. Never substitute a later one."""
        key = view['stamp_ns']
        if key in self.images:
            slot = self._selected[key]
            if view != slot['image'] or payload != self.images[key]:
                slot.setdefault('error', 'image_conflict')
            return False
        if self.full:
            return False
        slot = self._pending.pop(key, {})
        if key <= self._evicted_through:
            slot.setdefault('error', 'metadata_window_lost')
        slot.update(image=_record(view), received_ns=received_ns)
        self._selected[key] = slot
        self.images[key] = payload
        return True

    def _metadata(self, kind, view):
        slot = self._slot(view['stamp_ns'])
        if slot is not None:
            value = _record(view)
            if slot.setdefault(kind, value) != value:
                slot.setdefault('error', kind + '_conflict')

    def info(self, view):
        self.info_seen = True
        self._metadata('camera_info', view)

    def detections(self, view):
        tags = view.get('tags')
        if (isinstance(tags, list)
                and all(isinstance(d, dict) and type(d.get('id')) is int for d in tags)):
            view = {**view, 'tags': sorted(tags, key=lambda tag: tag['id'])}
        self._metadata('detections', view)

    def transform(self, child, view):
        if child not in self._tags:
            return
        slot = self._slot(view['stamp_ns'])
        if slot is not None:
            value = _record(view)
            original = slot.setdefault('transforms', {}).setdefault(child, value)
            if not _same_tf(original, value):
                original['conflict'] = True

    def report(self, *, capture_started):
        """Retain the actual message views used, not simulator truth or cached poses."""
        rows = []
        last = None
        reference = None
        for index, (key, slot) in enumerate(self._selected.items()):
            image, received = dict(slot['image']), slot['received_ns']
            info = slot.get('camera_info')
            age, error = _timing(key, received, last)
            last = (key, received)
            intrinsics = _intrinsics(info)
            if intrinsics and reference and intrinsics != reference:
                error = error or 'camera_intrinsics_changed'
            image['error'] = image.get('error') or slot.get('error') or error
            detections, transforms = slot.get('detections'), slot.get('transforms', {})
            row = observations(self.calibration, image, info, detections, transforms,
                               require_pixels=True)
            # An invalid first CameraInfo is itself recorded as a failure. Do
            # not let its bad matrix mark later well-formed frames as changed.
            if reference is None and any(obj['available'] for obj in row['objects'].values()):
                reference = intrinsics
            row.update(image_age_at_receive_s=age, image='frame-%03d.png' % index,
                       camera_info=info, evidence=dict(image=image, received_ns=received,
                                                      detections=detections, transforms=transforms))
            rows.append(row)
        complete = capture_started is True and self.full and all(
            obj['available'] for row in rows for obj in row['objects'].values())
        return dict(source='VISION_APRILTAG', mode='READ_ONLY', capture_schema_version=2,
                    calibration_sha256=calibration_digest(self.calibration),
                    status='OBSERVATIONS_AVAILABLE' if complete else 'UNAVAILABLE',
                    accuracy_assessed=False, requested_frames=self.requested,
                    capture_started=capture_started,
                    start_condition='metadata_publishers_matched_and_camera_info_received',
                    captured_frames=len(rows), frames=rows)


def verify_evidence(capture, calibration, *, required=False):
    """Recompute v2 observations. No claim of authenticity or current scene state.

    The caller separately checks the summary's types, declared count, names,
    availability and geometry. A partial v2 record must not become a legacy one.
    """
    frames = capture['frames']
    if ('capture_schema_version' not in capture and 'calibration_sha256' not in capture
            and not any('evidence' in frame for frame in frames)
            and not any('max_reprojection_error_px' in obj for frame in frames
                        for obj in frame['objects'].values())):
        if required:
            raise ValueError('a version 2 visual capture with evidence is required')
        return 'LEGACY_UNBOUND'
    if (type(capture.get('capture_schema_version')) is not int
            or capture['capture_schema_version'] != 2 or capture.get('accuracy_assessed') is not False):
        raise ValueError('invalid or unsupported visual capture version')
    if capture.get('calibration_sha256') != calibration_digest(calibration):
        raise ValueError('visual calibration does not match the capture')
    last = None
    reference = None
    for index, row in enumerate(frames):
        evidence, info = row.get('evidence'), row.get('camera_info')
        if not isinstance(evidence, dict) or not isinstance(info, dict):
            raise ValueError('missing per-frame visual evidence')
        image, received = evidence.get('image'), evidence.get('received_ns')
        stamp = row['image_stamp_ns']
        age, error = _timing(stamp, received, last)
        if error or row['image_age_at_receive_s'] != age:
            raise ValueError(error or 'image age does not match recorded clocks')
        last = (stamp, received)
        if (not isinstance(image, dict) or image.get('error') != ''
                or image.get('stamp_ns') != stamp or image.get('frame_id') != row['camera_frame']
                or row.get('image') != 'frame-%03d.png' % index):
            raise ValueError('visual image does not match recorded evidence')
        if index == 0:
            reference = _intrinsics(info)
        elif _intrinsics(info) != reference:
            raise ValueError('camera intrinsics changed during visual capture')
        replay = observations(calibration, image, info, evidence.get('detections'),
                              evidence.get('transforms'), require_pixels=True)
        for name, expected in replay['objects'].items():
            if not expected['available']:
                raise ValueError('unusable visual evidence for %s: %s' % (name, expected['reason']))
            item = row['objects'][name]
            residual = item.get('max_reprojection_error_px')
            if (type(residual) not in (float, int) or not math.isfinite(residual)
                    or abs(residual - expected['max_reprojection_error_px']) > 1e-8
                    or math.dist(item['world_center_m'], expected['world_center_m']) > 1e-9):
                raise ValueError('visual summary disagrees with evidence for ' + name)
    return 'REPLAYED_V2'
