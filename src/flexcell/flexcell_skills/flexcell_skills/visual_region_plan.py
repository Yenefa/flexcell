"""Plan table-top clearing from a recorded visual snapshot; no actuator I/O."""
from itertools import combinations
import math

from flexcell_skills.vision_capture import verify_evidence
from flexcell_skills.vision_geometry import validate_calibration

BOX_SIDE_M = .035
BOX_RADIUS_M = math.sqrt(3.) * BOX_SIDE_M / 2.
BOX_INNER_RADIUS_M = BOX_SIDE_M / 2.
BOX_CENTER_Z_M = BOX_SIDE_M / 2.
# Never decide a strict geometric inequality on sub-nanometre rounding
# differences between the stored and recomputed centres.
MIN_DECISION_SLACK_M = 1e-8


def vector(value, length, label):
    if (not isinstance(value, (list, tuple)) or len(value) != length
            or any(isinstance(v, bool) or not isinstance(v, (int, float))
                   or not math.isfinite(v) for v in value)):
        raise ValueError(label + ' must contain %d finite numbers' % length)
    return tuple(float(v) for v in value)


def rectangle_distance(point, region):
    xmin, xmax, ymin, ymax = region
    distance = math.hypot(max(xmin - point[0], 0., point[0] - xmax),
                          max(ymin - point[1], 0., point[1] - ymax))
    if not math.isfinite(distance):
        raise ValueError('region distance is not representable')
    return distance


def _margin(value):
    margin = vector([value], 1, 'position margin')[0]
    if not 0. <= margin < BOX_INNER_RADIUS_M:
        raise ValueError('position margin must be nonnegative and below the box half-side')
    return margin


def _snapshot(capture, calibration, margin, require_evidence):
    """Keep the entire candidate position set for each box, not just frame 0.

    Every declared frame is checked; later good frames never replace an invalid
    first observation. The record is a snapshot, not a claim of current pose.
    """
    if not isinstance(capture, dict) or not isinstance(calibration, dict):
        raise ValueError('capture and calibration must be objects')
    try:
        validate_calibration(calibration)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError('invalid visual calibration: ' + str(exc)) from exc
    names = {tag['object'] for tag in calibration['tags']}
    if not 1 <= len(names) <= 3 or not all(isinstance(n, str) and n.strip() for n in names):
        raise ValueError('this task supports one to three declared 35 mm boxes')
    frames = capture.get('frames')
    count = capture.get('requested_frames')
    if (capture.get('source') != 'VISION_APRILTAG' or capture.get('mode') != 'READ_ONLY'
            or capture.get('status') != 'OBSERVATIONS_AVAILABLE'
            or capture.get('capture_started') is not True
            or type(count) is not int or not 1 <= count <= 20
            or not isinstance(frames, list) or len(frames) != count
            or type(capture.get('captured_frames')) is not int
            or capture['captured_frames'] != count):
        raise ValueError('a complete AprilTag capture is required')
    samples, last_stamp = [], 0
    for frame in frames:
        if not isinstance(frame, dict):
            raise ValueError('each visual frame must be an object')
        stamp = frame.get('image_stamp_ns')
        if (frame.get('source') != 'VISION_APRILTAG'
                or frame.get('camera_frame') != calibration['camera_frame']
                or type(stamp) is not int or stamp <= last_stamp):
            raise ValueError('visual frames must have matching camera identity and increasing stamps')
        last_stamp = stamp
        age = frame.get('image_age_at_receive_s')
        if (isinstance(age, bool) or not isinstance(age, (int, float))
                or not math.isfinite(age) or not -.05 <= age <= 1.):
            raise ValueError('image was stale or unsynchronised at capture')
        objects = frame.get('objects')
        if not isinstance(objects, dict) or set(objects) != names:
            raise ValueError('every calibrated object must appear exactly once')
        positions = {}
        for name in sorted(names):
            obj = objects[name]
            if not isinstance(obj, dict) or obj.get('available') is not True or obj.get('reason') != '':
                raise ValueError('visual object unavailable or ambiguous: ' + name)
            point = vector(obj.get('world_center_m'), 3, 'visual centre for ' + name)
            if abs(point[2] - BOX_CENTER_Z_M) > margin:
                raise ValueError('visual box is not at the declared table height: ' + name)
            positions[name] = point
        samples.append(positions)
    series = {name: tuple(row[name] for row in samples) for name in sorted(names)}
    # A first-frame-only check misses +9 to -9 mm excursions about frame 0.
    spread = {name: max((math.dist(a, b) for a, b in combinations(points, 2)), default=0.)
              for name, points in series.items()}
    if any(value > margin for value in spread.values()):
        raise ValueError('scene moved during the visual capture')
    binding = verify_evidence(capture, calibration, required=require_evidence)
    return series, spread, binding


def snapshot_positions(capture, calibration, margin, *, require_evidence=False):
    """Return only validated first-frame positions for callers not building a plan."""
    series, _, _ = _snapshot(capture, calibration, _margin(margin), require_evidence)
    return {name: points[0] for name, points in series.items()}


def plan_region(capture, calibration, region, staging, position_margin_m=.010, *, require_evidence=False):
    """Select by visual footprint, clear all selected boxes, then restore them.

    Staging candidates are supplied by the caller. A bounded search avoids a
    greedy choice blocking the remaining boxes. It checks endpoint footprints,
    not arm reachability or paths; existing live Observe/MoveIt checks remain
    required. Restore targets use visual XY and the known fixture height.
    """
    region = vector(region, 4, 'region')
    if region[0] >= region[1] or region[2] >= region[3]:
        raise ValueError('region requires xmin < xmax and ymin < ymax')
    margin = _margin(position_margin_m)
    if not isinstance(staging, (list, tuple)) or len(staging) > 16:
        raise ValueError('at most sixteen staging candidates are supported')
    candidates = list(dict.fromkeys(vector(p, 2, 'staging point') for p in staging))
    series, spread, binding = _snapshot(capture, calibration, margin, require_evidence)
    positions = {n: points[0] for n, points in series.items()}
    inside, outside = BOX_INNER_RADIUS_M - margin, BOX_RADIUS_M + margin
    selected, bounds = [], {}
    for name, points in series.items():
        distances = [rectangle_distance(point, region) for point in points]
        nearest, farthest = min(distances), max(distances)
        # The capture records centres, not box attitude. The inscribed sphere
        # proves intersection; the circumscribed sphere proves separation.
        # Between those bounds, moving an actually outside box would violate
        # the request to leave outside objects alone, so refuse the ambiguity.
        # The classification must hold for every sampled centre, even when
        # the observed drift is too small to fail the motion check.
        if inside - farthest > MIN_DECISION_SLACK_M:
            selected.append(name)
            slack = inside - farthest
        elif nearest - outside > MIN_DECISION_SLACK_M:
            slack = nearest - outside
        else:
            raise ValueError('region membership is ambiguous within the position margin: ' + name)
        bounds[name] = dict(region_distance_range_m=[nearest, farthest],
                            membership_slack_m=slack, centre_spread_m=spread[name])
    clearance = 2. * outside
    candidates = [p for p in candidates
                  if rectangle_distance(p, region) - outside > MIN_DECISION_SLACK_M]
    initial = {name: (p[0], p[1], BOX_CENTER_Z_M) for name, p in positions.items()}

    def free(state, moving, target):
        # Unmoved objects occupy the union of all sampled envelopes. Once
        # moved, a box has one fixed planned endpoint with the same margin.
        return all(math.dist(target[:2], p[:2]) - clearance > MIN_DECISION_SLACK_M
                   for name, points in state.items() if name != moving for p in points)

    def restore(state, clears):
        state = dict(state)
        for name, _ in reversed(clears):
            if not free(state, name, initial[name]):
                return False
            state[name] = (initial[name],)
        return True

    def search(state, remaining, clears):
        if not remaining:
            return clears if restore(state, clears) else None
        for name in remaining:
            for point in candidates:
                target = (*point, BOX_CENTER_Z_M)
                if free(state, name, target):
                    after = {**state, name: (target,)}
                    result = search(after, [n for n in remaining if n != name], clears + [(name, target)])
                    if result is not None:
                        return result
        return None

    clears = search(series, selected, [])
    if clears is None:
        raise ValueError('no clear-and-restore sequence fits the declared staging candidates')
    moves = []
    for phase, entries in [('clear', clears),
                           ('restore', [(name, initial[name]) for name, _ in reversed(clears)])]:
        for name, target in entries:
            moves.append(dict(phase=phase, object_name=name, target_world_m=list(target)))
    frames = capture['frames']
    first = frames[0]
    residuals = None
    if binding == 'REPLAYED_V2':
        residuals = {name: max(f['objects'][name]['max_reprojection_error_px'] for f in frames)
                     for name in series}
    envelope = dict(frames=len(frames), last_image_stamp_ns=frames[-1]['image_stamp_ns'],
                    interior_limit_m=inside, exterior_limit_m=outside, endpoint_clearance_m=clearance,
                    min_decision_slack_m=MIN_DECISION_SLACK_M, objects=bounds)
    return dict(schema_version=1, status='PLANNED', source='VISION_APRILTAG',
                max_reprojection_error_px=residuals, observed_envelope=envelope,
                observation_contract=binding, execution_ready=False, motion_dispatched=False,
                image_stamp_ns=first['image_stamp_ns'], image=first.get('image'),
                camera_frame=first['camera_frame'], region_xy_m=list(region),
                box_size_m=[BOX_SIDE_M] * 3, position_margin_m=margin,
                initial_visual_centres_m={n: list(p) for n, p in positions.items()},
                selected_objects=selected,
                untouched_objects=sorted(set(positions) - set(selected)),
                clear_complete_after=len(clears), moves=moves,
                requires_live_observe=True)
