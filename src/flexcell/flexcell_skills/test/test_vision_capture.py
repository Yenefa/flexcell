"""Synthetic messages only, including correspondences independent of the reader."""
from copy import deepcopy
from itertools import permutations
import json
import math
from pathlib import Path
import subprocess
import sys

import pytest

from flexcell_skills.vision_capture import CaptureWindow, calibration_digest, load_vision_json
from flexcell_skills.vision_geometry import MAX_REPROJECTION_PX, validate_calibration
from flexcell_skills.visual_region_plan import BOX_RADIUS_M, plan_region, snapshot_positions

ROOT = Path(__file__).resolve().parents[4]
A, B = 'target_box_a', 'target_box_b'
T = 1_000_000_000
REGION = [.19, .28, -.21, .04]
STAGING = [[.10, .10]]


def calibration():
    # Ceiling camera, optical x/y/z axes aligned with world +X/-Y/-Z.
    return dict(camera_frame='eye', camera_sdf_pose=[0., 0., .5352, 0., math.pi/2, math.pi/2],
                tag_size_m=.025, tags=[
                    dict(id=i, object=name, frame='t%d' % i,
                         tag_to_center=[0., 0., -.0177, 0., 0., 0., 1.])
                    for i, name in enumerate((A, B))])


def frame(t=T, a=(.22, 0.), b=(.12, -.05)):
    header = dict(stamp_ns=t, frame_id='eye')
    image = dict(header, width=1280, height=960)
    info = dict(image, p=[800., 0., 640., 0., 0., 800., 480., 0., 0., 0., 1., 0.], d=[])
    detections, transforms = dict(header, tags=[]), {}
    for i, (x, y) in enumerate((a, b)):
        # Tag centre depth 0.500 m; 25 mm black square subtends 40 px.
        u, v = 640 + 1600*x, 480 - 1600*y
        detections['tags'].append(dict(
            id=i, family='tag36h11', hamming=0, margin=80., centre_px=[u, v],
            corners_px=[[u-20, v+20], [u+20, v+20], [u+20, v-20], [u-20, v-20]]))
        transforms['t%d' % i] = dict(header, pose=[x, -y, .5, 1., 0., 0., 0.])
    return image, info, detections, transforms


def feed(window, views, *, order='icdt', delay=100_000_000, payload=b'same'):
    image, info, detections, transforms = views
    for event in order:
        if event == 'i':
            window.image(image, image['stamp_ns'] + delay, payload)
        elif event == 'c':
            window.info(info)
        elif event == 'd':
            window.detections(detections)
        elif event == 't':
            for child, tf in transforms.items():
                window.transform(child, tf)


def capture(*views, **kwargs):
    window = CaptureWindow(calibration(), len(views))
    for value in views:
        feed(window, value, **kwargs)
    return window.report(capture_started=True)


def plan(report, *, config=None, strict=True):
    return plan_region(report, config or calibration(), REGION, STAGING, require_evidence=strict)


def expect_block(report, reason, index=0, name=A):
    assert report['status'] == 'UNAVAILABLE'
    row = report['frames'][index]['objects'][name]
    assert row['available'] is False and row['reason'] == reason
    assert 'world_center_m' not in row
    json.dumps(report, allow_nan=False)
    with pytest.raises(ValueError):
        plan(report)


def test_any_transport_order_and_identical_retransmissions_keep_the_same_plan():
    views = frame()
    before = deepcopy(views)
    normal = capture(views)
    assert normal['status'] == 'OBSERVATIONS_AVAILABLE' and normal['accuracy_assessed'] is False
    for order in permutations('icdt'):
        assert capture(views, order=order*2) == normal
    assert views == before
    result = plan(json.loads(json.dumps(normal)))
    assert result['observation_contract'] == 'REPLAYED_V2'
    assert result['selected_objects'] == [A] and result['untouched_objects'] == [B]
    assert result['initial_visual_centres_m'][A] == pytest.approx([.22, 0., .0175])
    assert result['requires_live_observe']
    assert not result['execution_ready'] and not result['motion_dispatched']


def test_tag_order_and_quaternion_sign_do_not_change_the_observation():
    window = CaptureWindow(calibration(), 1)
    views = frame()
    feed(window, views)
    views[2]['tags'].reverse()
    views[3]['t1']['pose'][3] *= -1
    feed(window, views)
    assert window.report(capture_started=True) == capture(frame())


def test_failed_or_empty_capture_cannot_claim_availability():
    window = CaptureWindow(calibration(), 2)
    assert window.report(capture_started=False)['status'] == 'UNAVAILABLE'
    feed(window, frame())
    feed(window, frame())  # a retransmission is not the second image
    assert window.report(capture_started=True)['status'] == 'UNAVAILABLE'
    feed(window, frame(2*T))
    assert window.report(capture_started=False)['status'] == 'UNAVAILABLE'


def test_same_stamp_tf_swap_is_not_a_valid_change_of_identity():
    image, info, detections, tf = frame()
    tf['t0'], tf['t1'] = tf['t1'], tf['t0']
    report = capture((image, info, detections, tf))
    for name in (A, B):
        expect_block(report, 'tag_reprojection_mismatch', name=name)


def test_centroid_alone_cannot_confirm_the_size_and_depth_pairing():
    views = frame()
    pose = views[3]['t0']['pose']
    pose[:3] = [v * 1.2 for v in pose[:3]]  # same pixel centre, wrong depth
    expect_block(capture(views), 'tag_reprojection_mismatch')


@pytest.mark.parametrize('offset,allowed', [(0., True), (1.5, True), (1.500001, False)])
def test_each_corner_must_individually_fit_the_pixel_budget(offset, allowed):
    views = frame()
    views[2]['tags'][0]['corners_px'][2][0] += offset
    report = capture(views)
    assert MAX_REPROJECTION_PX == 1.5
    if allowed:
        assert plan(report)['selected_objects'] == [A]
    else:
        expect_block(report, 'tag_reprojection_mismatch')


@pytest.mark.parametrize('problem,reason', [
    ('missing_pixels', 'tag_pixels_invalid'), ('nonfinite_pixels', 'tag_pixels_invalid'),
    ('wrong_family', 'tag_family_mismatch'), ('false_hamming', 'tag_quality_invalid'),
    ('invisible', 'tag_missing'), ('duplicate', 'tag_ambiguous'),
    ('noninteger_id', 'detections_invalid'), ('reversed', 'tag_pixels_degenerate'),
    ('collinear', 'tag_pixels_degenerate'), ('pixel_outside', 'tag_pixels_invalid'),
    ('behind', 'tag_not_in_front'), ('zero_depth', 'tag_not_in_front'),
    ('missing_tf', 'tag_transform_unmatched'), ('wrong_tf_stamp', 'tag_transform_unmatched'),
    ('wrong_tf_parent', 'tag_transform_unmatched'), ('bad_P', 'camera_uncalibrated'),
    ('stereo', 'camera_uncalibrated'), ('nan_P', 'camera_uncalibrated'),
    ('bad_image_size', 'invalid_image_header'), ('noninteger_size', 'camera_info_size_mismatch'),
])
def test_bad_message_does_not_get_a_world_pose(problem, reason):
    image, info, detections, tf = frame()
    obj = detections['tags'][0]
    if problem == 'missing_pixels': del obj['corners_px']
    elif problem == 'nonfinite_pixels': obj['centre_px'][0] = math.inf
    elif problem == 'wrong_family': obj['family'] = 'tag25h9'
    elif problem == 'false_hamming': obj['hamming'] = False
    elif problem == 'invisible': del detections['tags'][0]
    elif problem == 'duplicate': detections['tags'].append(obj)
    elif problem == 'noninteger_id': obj['id'] = False
    elif problem == 'reversed': obj['corners_px'].reverse()
    elif problem == 'collinear': obj['corners_px'][2] = obj['centre_px']
    elif problem == 'pixel_outside': obj['centre_px'][1] = 960.
    elif problem == 'behind': tf['t0']['pose'][2] = -.5
    elif problem == 'zero_depth': tf['t0']['pose'][2] = 0.
    elif problem == 'missing_tf': del tf['t0']
    elif problem == 'wrong_tf_stamp': tf['t0']['stamp_ns'] -= 1
    elif problem == 'wrong_tf_parent': tf['t0']['frame_id'] = 'world'
    elif problem == 'bad_P': info['p'][10] = 0.
    elif problem == 'stereo': info['p'][3] = 1.
    elif problem == 'nan_P': info['p'][0] = math.nan
    elif problem == 'bad_image_size': image['width'] = 0
    elif problem == 'noninteger_size': info['width'] = 1280.
    report = capture((image, info, detections, tf), frame(2*T))
    expect_block(report, reason)
    assert report['frames'][1]['objects'][A]['available']  # no cherry-picking


@pytest.mark.parametrize('event,reason', [('i', 'image_conflict'), ('c', 'camera_info_conflict'),
                                          ('d', 'detections_conflict'), ('t', 'tag_transform_conflict')])
@pytest.mark.parametrize('first_bad', [True, False])
def test_conflicts_are_sticky_in_either_arrival_order(event, reason, first_bad):
    normal, other = frame(), frame()
    other[1]['p'][0] = 0.
    other[2]['tags'].clear()
    other[3]['t0']['pose'][0] += .02
    window = CaptureWindow(calibration(), 1)
    if first_bad:
        feed(window, other, order=event, payload=b'other')
    feed(window, normal)
    if not first_bad:
        feed(window, other, order=event, payload=b'other')
    feed(window, normal)
    report = window.report(capture_started=True)
    expect_block(report, reason)
    if event == 't':
        assert report['frames'][0]['objects'][B]['available']


def test_selected_messages_cannot_be_evicted_during_postroll():
    window = CaptureWindow(calibration(), 2)
    feed(window, frame())
    for i in range(2, 102):
        feed(window, frame(i*T), order='cdt')
    feed(window, frame(102*T))
    for i in range(103, 203):
        feed(window, frame(i*T), order='cdt')
    assert plan(window.report(capture_started=True))['selected_objects'] == [A]


def test_evicted_conflict_cannot_be_replaced_by_a_clean_message():
    window = CaptureWindow(calibration(), 1)
    initial = frame()
    initial[2]['tags'].clear()
    feed(window, initial, order='d')
    for i in range(2, 35):
        feed(window, frame(i*T), order='d')
    feed(window, frame())
    expect_block(window.report(capture_started=True), 'metadata_window_lost')


@pytest.mark.parametrize('delay,ok', [(-50_000_000, True), (T, True), (-50_000_001, False), (T+1, False)])
def test_receive_time_limits_are_inclusive_in_integer_nanoseconds(delay, ok):
    report = capture(frame(), delay=delay)
    if ok:
        assert plan(report)['selected_objects'] == [A]
    else:
        expect_block(report, 'image_clock_mismatch_or_stale')


def test_clock_steps_and_intrinsic_drift_do_not_produce_a_complete_capture():
    expect_block(capture(frame(2*T), frame()), 'nonmonotonic_image_stamp', 1)
    window = CaptureWindow(calibration(), 2)
    feed(window, frame(), delay=T)
    feed(window, frame(T+100_000_000))
    expect_block(window.report(capture_started=True), 'image_receive_clock_reset', 1)
    later = frame(2*T)
    later[1]['p'][0] += .1
    expect_block(capture(frame(), later), 'camera_intrinsics_changed', 1)


def test_equal_and_opposite_drift_is_not_stable_just_because_first_sample_is_central():
    report = capture(frame(), frame(2*T, a=(.229, 0.)), frame(3*T, a=(.211, 0.)))
    assert report['status'] == 'OBSERVATIONS_AVAILABLE'
    with pytest.raises(ValueError, match='scene moved'):
        plan(report)


@pytest.mark.parametrize('fault', ['calibration', 'stamp', 'receive', 'age', 'pixels', 'world',
                                   'tf', 'missing_camera_info', 'missing_pixels', 'residual',
                                   'version_only', 'evidence_only', 'invalid_version', 'assessment'])
def test_v2_replay_rejects_mismatches_even_with_a_favourable_summary(fault):
    config = calibration()
    report = capture(frame(), frame(2*T))
    row = report['frames'][1]
    evidence = row['evidence']
    if fault == 'calibration': config['tags'][0]['tag_to_center'][0] = .01
    elif fault == 'stamp': row['image_stamp_ns'] += 1
    elif fault == 'receive': evidence['received_ns'] -= 1
    elif fault == 'age': row['image_age_at_receive_s'] = .02
    elif fault == 'pixels': evidence['detections']['tags'][0]['centre_px'][0] += 2
    elif fault == 'world': row['objects'][A]['world_center_m'][0] += .001
    elif fault == 'tf': evidence['transforms']['t0']['stamp_ns'] = T
    elif fault == 'missing_camera_info': del row['camera_info']
    elif fault == 'missing_pixels': del evidence['detections']['tags'][0]['corners_px']
    elif fault == 'residual': row['objects'][A]['max_reprojection_error_px'] = .5
    elif fault == 'version_only': del report['calibration_sha256']
    elif fault == 'evidence_only': del report['capture_schema_version']
    elif fault == 'invalid_version': report['capture_schema_version'] = 2.
    elif fault == 'assessment': report['accuracy_assessed'] = True
    with pytest.raises(ValueError):
        plan(report, config=config, strict=False)


@pytest.mark.parametrize('key,value', [('tag_size_m', True), ('camera_frame', 'world'),
                                        ('camera_frame', ' '), ('camera_sdf_pose', [False]*6)])
def test_invalid_calibration_values_cannot_alias_numbers_or_frames(key, value):
    config = calibration()
    config[key] = value
    with pytest.raises(ValueError):
        validate_calibration(config)


def test_legacy_summary_cannot_meet_the_evidence_requirement():
    report = capture(frame())
    del report['capture_schema_version'], report['calibration_sha256']
    row = report['frames'][0]
    del row['evidence']
    with pytest.raises(ValueError):
        plan(report, strict=False)  # partially stripped v2 cannot be downgraded
    for obj in row['objects'].values():
        del obj['max_reprojection_error_px']
    assert plan(report, strict=False)['observation_contract'] == 'LEGACY_UNBOUND'
    with pytest.raises(ValueError, match='evidence'):
        plan(report)


def test_json_and_cli_reject_ambiguous_duplicate_keys_without_a_partial_plan(tmp_path):
    config = calibration()
    report = capture(frame())
    assert calibration_digest(dict(reversed(config.items()))) == report['calibration_sha256']
    conf, obs = tmp_path/'vision.json', tmp_path/'observations.json'
    conf.write_text(json.dumps(config))
    obs.write_text(json.dumps(report))
    cmd = [sys.executable, str(ROOT/'scripts/plan_region.py'), '--calibration', str(conf),
           '--observations', str(obs), '--require-evidence',
           '--region', *map(str, REGION), '--staging', *map(str, STAGING[0])]
    planned = subprocess.run(cmd, text=True, capture_output=True, check=True)
    assert json.loads(planned.stdout)['selected_objects'] == [A]
    obs.write_text('{"frames": [], ' + json.dumps(report)[1:])
    stopped = subprocess.run(cmd, text=True, capture_output=True)
    failure = json.loads(stopped.stdout)
    assert stopped.returncode == 1 and failure['status'] == 'UNAVAILABLE'
    assert 'duplicate' in failure['reason'] and 'moves' not in failure
    for token in ('NaN', 'Infinity', '1e1000'):
        with pytest.raises(ValueError):
            load_vision_json('{"value":' + token + '}')


@pytest.mark.parametrize('start,middle', [(.184, .178), (.148, .154)])
def test_membership_can_become_ambiguous_with_less_than_ten_mm_of_motion(start, middle):
    # The first and last observations agree. Only the middle one loses margin.
    report = capture(frame(a=(start, 0.)), frame(2*T, a=(middle, 0.)), frame(3*T, a=(start, 0.)))
    assert snapshot_positions(report, calibration(), .010)[A][0] == pytest.approx(start)
    with pytest.raises(ValueError, match='membership is ambiguous'):
        plan(report)


def test_a_stage_clear_against_the_first_frame_may_be_blocked_by_an_untouched_box_later():
    w = capture(frame(b=(.10, -.10)), frame(2*T, b=(.10, -.093)))
    risky, spare = [.10, -.018], [.10, .15]
    assert .082 > 2*(BOX_RADIUS_M + .010) > .075
    with pytest.raises(ValueError, match='no clear-and-restore'):
        plan_region(w, calibration(), REGION, [risky])
    result = plan_region(w, calibration(), REGION, [risky, spare])
    assert result['moves'][0]['target_world_m'][:2] == spare
    assert result['selected_objects'] == [A] and result['untouched_objects'] == [B]
    assert result['observed_envelope']['objects'][B]['centre_spread_m'] == pytest.approx(.007)


def test_restore_must_also_be_clear_against_every_position_of_untouched_boxes():
    poses = [frame(b=(.137, 0.)), frame(2*T, b=(.143, 0.))]
    with pytest.raises(ValueError, match='no clear-and-restore'):
        plan_region(capture(*poses), calibration(), REGION, [[.10, .15], [.10, -.15]])


def test_geometric_explanation_keeps_pixel_and_metre_quantities_separate():
    early, late = frame(a=(.188, 0.)), frame(2*T, a=(.185, 0.))
    late[2]['tags'][0]['centre_px'][0] += 1.
    result = plan(capture(early, late))
    envelope = result['observed_envelope']
    assert envelope['frames'] == 2 and envelope['last_image_stamp_ns'] == 2*T
    assert envelope['interior_limit_m'] == pytest.approx(.0075)
    assert envelope['exterior_limit_m'] == pytest.approx(.010 + .035 * math.sqrt(3) / 2)
    assert envelope['endpoint_clearance_m'] == 2 * envelope['exterior_limit_m']
    evidence = envelope['objects'][A]
    assert evidence['region_distance_range_m'] == pytest.approx([.002, .005])
    assert evidence['membership_slack_m'] == pytest.approx(.0025)
    assert evidence['centre_spread_m'] == pytest.approx(.003)
    assert result['max_reprojection_error_px'][A] == pytest.approx(1.)
    # Same first measured restoration point, not an average or a later frame.
    assert result['moves'][-1]['target_world_m'] == pytest.approx([.188, 0., .0175])


@pytest.mark.parametrize('gap', [.0075, .010 + .035 * math.sqrt(3) / 2])
def test_tangent_decisions_are_not_made_on_floating_point_rounding(gap):
    with pytest.raises(ValueError, match='membership is ambiguous'):
        plan(capture(frame(a=(REGION[0] - gap, 0.))))


@pytest.mark.parametrize('margin', [math.nan, True, -.001, .018])
def test_direct_snapshot_reader_cannot_bypass_margin_validation(margin):
    with pytest.raises(ValueError):
        snapshot_positions(capture(frame()), calibration(), margin)
