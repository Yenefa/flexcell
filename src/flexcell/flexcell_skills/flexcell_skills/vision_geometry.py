"""Read-only camera/tag geometry. No simulator state or actuator interfaces."""
import math

from flexcell_skills.joint_follow import _multiply, _pose


# Fixed-camera, rectified monocular profile. This is an image-space consistency
# tolerance (pixels), not a bound on metric error, depth, or calibration accuracy.
MAX_REPROJECTION_PX = 1.5


def _number(x):
    try:
        return type(x) in (int, float) and math.isfinite(x)
    except OverflowError:
        return False


def _vector(value, size):
    return (isinstance(value, (list, tuple)) and len(value) == size
            and all(_number(x) for x in value))


def compose(parent, child):
    p, q = _pose(parent)
    c, r = _pose(child)
    rotated = _multiply(_multiply(q, c + [0.]), [-q[0], -q[1], -q[2], q[3]])
    result = [p[i] + rotated[i] for i in range(3)] + _multiply(q, r)
    if not all(math.isfinite(x) for x in result):
        raise ValueError('composed transform is not finite')
    return result


def optical_pose(camera_sdf_pose):
    """Gazebo camera: X forward, Y left, Z up; optical: Z forward, X right, Y down."""
    if not _vector(camera_sdf_pose, 6):
        raise ValueError('camera extrinsic must contain six finite values')
    x, y, z, roll, pitch, yaw = camera_sdf_pose
    cr, cp, cy = [math.cos(v / 2) for v in (roll, pitch, yaw)]
    sr, sp, sy = [math.sin(v / 2) for v in (roll, pitch, yaw)]
    q = [sr*cp*cy-cr*sp*sy, cr*sp*cy+sr*cp*sy,
         cr*cp*sy-sr*sp*cy, cr*cp*cy+sr*sp*sy]
    return compose([x, y, z] + q, [0., 0., 0., -.5, .5, -.5, .5])


def validate_calibration(calibration):
    def identifier(name):
        return isinstance(name, str) and name and name.strip() == name

    if not isinstance(calibration, dict):
        raise ValueError('calibration must be an object')
    optical_pose(calibration.get('camera_sdf_pose'))
    size, frame = calibration.get('tag_size_m'), calibration.get('camera_frame')
    if not _number(size) or size <= 0 or not identifier(frame) or frame == 'world':
        raise ValueError('camera frame and positive tag size are required')
    tags = calibration.get('tags')
    if not isinstance(tags, list) or not tags:
        raise ValueError('at least one tag is required')
    for tag in tags:
        if (not isinstance(tag, dict) or type(tag.get('id')) is not int or tag['id'] < 0
                or not identifier(tag.get('object')) or not identifier(tag.get('frame'))
                or tag['frame'] in ('world', frame)):
            raise ValueError('invalid tag identity')
        _pose(tag.get('tag_to_center'))
    for key in ('id', 'object', 'frame'):
        if len({tag[key] for tag in tags}) != len(tags):
            raise ValueError('duplicate tag ' + key)


def _matches(view, stamp, frame):
    return (isinstance(view, dict) and type(view.get('stamp_ns')) is int
            and view['stamp_ns'] == stamp and view.get('frame_id') == frame)


def _camera_error(image, info):
    if not _matches(info, image['stamp_ns'], image['frame_id']):
        return 'camera_info_unmatched'
    if any(type(info.get(k)) is not int or info[k] != image[k] for k in ('width', 'height')):
        return 'camera_info_size_mismatch'
    p, d = info.get('p'), info.get('d')
    # The configured PnP detector uses only fx, fy, cx, cy. A stereo baseline
    # or noncanonical last row cannot be silently interpreted as this camera.
    if (not _vector(p, 12) or p[0] <= 0 or p[5] <= 0
            or not 0 < p[2] < image['width'] or not 0 < p[6] < image['height']
            or any(abs(p[k]) > 1e-9 for k in (1, 3, 4, 7, 8, 9, 11))
            or abs(p[10] - 1.) > 1e-9
            or not isinstance(d, (list, tuple)) or not all(_number(v) for v in d)):
        return 'camera_uncalibrated'
    if any(abs(v) > 1e-9 for v in d):
        return 'image_requires_rectification'
    return ''


def _cross(a, b, c):
    return (b[0]-a[0]) * (c[1]-a[1]) - (b[1]-a[1]) * (c[0]-a[0])


def _pixel_check(detection, pose, size, info):
    """Check the tag identity/TF pairing, not just matching timestamps.

    Corner correspondence follows christianrauch/apriltag_ros 3.4.0
    src/pose_estimation.cpp::pnp. The tag origin is the black square centre,
    *not* the offset box centre. For a visible face in y-down image axes the
    corners turn clockwise numerically (negative signed area).
    """
    centre, corners = detection.get('centre_px'), detection.get('corners_px')
    if not isinstance(corners, (list, tuple)) or len(corners) != 4:
        return 'tag_pixels_invalid', None
    measured = [centre, *corners]
    if any(not _vector(pt, 2) or not (0 <= pt[0] < info['width'] and 0 <= pt[1] < info['height'])
           for pt in measured):
        return 'tag_pixels_invalid', None
    for i in range(4):
        a, b, c = corners[i-2], corners[i-1], corners[i]
        if (_cross(a, b, c) >= 0 or _cross(a, b, centre) >= 0
                or math.dist(a, b) <= 2 * MAX_REPROJECTION_PX):
            return 'tag_pixels_degenerate', None

    p, s = info['p'], size / 2
    offsets = [(0., 0.), (-s, -s), (s, -s), (s, s), (-s, s)]
    worst = 0.
    for (dx, dy), pixel in zip(offsets, measured):
        x, y, z = compose(pose, [dx, dy, 0., 0., 0., 0., 1.])[:3]
        if z <= 0:
            return 'tag_not_in_front', None
        projected = (p[0] * (x / z) + p[2], p[5] * (y / z) + p[6])
        if not _vector(projected, 2):
            return 'tag_projection_invalid', None
        worst = max(worst, math.dist(projected, pixel))
    if not math.isfinite(worst):
        return 'tag_projection_invalid', None
    return ('tag_reprojection_mismatch' if worst > MAX_REPROJECTION_PX else ''), worst


def observations(calibration, image, info, detections, transforms, *, require_pixels=False):
    """Resolve one image. No simulator state, missing-tag fallback or TF cache.

    Old message views without pixels remain usable for geometry callers only.
    The capture and replay paths require both centre and ordered corners.
    """
    validate_calibration(calibration)
    if not isinstance(image, dict):
        raise ValueError('image metadata must be an object')
    stamp, frame = image.get('stamp_ns'), image.get('frame_id')
    error = image.get('error', '')
    if (not isinstance(error, str) or type(stamp) is not int or stamp <= 0
            or frame != calibration['camera_frame']
            or any(type(image.get(k)) is not int or image[k] <= 0 for k in ('width', 'height'))):
        error = 'invalid_image_header'
    error = error or _camera_error(image, info)
    if not _matches(detections, stamp, frame):
        error = error or 'detections_unmatched'
    tags = detections.get('tags') if isinstance(detections, dict) else None
    if (not isinstance(tags, list)
            or any(not isinstance(d, dict) or type(d.get('id')) is not int for d in tags)):
        error = error or 'detections_invalid'
    result = {}
    world_camera = optical_pose(calibration['camera_sdf_pose'])
    for tag in calibration['tags']:
        reason, estimate, residual = error, None, None
        if not reason:
            found = [d for d in tags if d['id'] == tag['id']]
            tf = transforms.get(tag['frame']) if isinstance(transforms, dict) else None
            if len(found) != 1:
                reason = 'tag_missing' if not found else 'tag_ambiguous'
            elif (type(found[0].get('hamming')) is not int or found[0]['hamming'] != 0
                  or not _number(found[0].get('margin')) or found[0]['margin'] <= 0):
                reason = 'tag_quality_invalid'
            elif require_pixels and found[0].get('family') != 'tag36h11':
                reason = 'tag_family_mismatch'
            elif not _matches(tf, stamp, frame):
                reason = 'tag_transform_unmatched'
            elif tf.get('conflict') is not None:
                reason = 'tag_transform_conflict'
            else:
                try:
                    pose = tf.get('pose')
                    translation, _ = _pose(pose)
                    if translation[2] <= 0:
                        reason = 'tag_not_in_front'
                    elif require_pixels or 'centre_px' in found[0] or 'corners_px' in found[0]:
                        reason, residual = _pixel_check(found[0], pose, calibration['tag_size_m'], info)
                    if not reason:
                        estimate = compose(compose(world_camera, pose), tag['tag_to_center'])
                except (TypeError, ValueError, OverflowError) as exc:
                    reason = 'tag_transform_invalid: ' + str(exc)
        row = {'available': not bool(reason), 'reason': reason}
        if residual is not None:
            row['max_reprojection_error_px'] = residual
        if estimate is not None:
            row['world_center_m'] = estimate[:3]
        result[tag['object']] = row
    return {'source': 'VISION_APRILTAG', 'image_stamp_ns': stamp,
            'camera_frame': frame, 'objects': result}
