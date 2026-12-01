"""layout.json must match worlds/flexcell_world.sdf and the real URDF/yaml."""
import xml.etree.ElementTree as ET
from pathlib import Path

from flexcell_safety import load_layout

REPO = Path(__file__).resolve().parents[4]
SDF = REPO / 'worlds' / 'flexcell_world.sdf'
URDF = (REPO / 'src' / 'open_manipulator' / 'open_manipulator_description' / 'urdf'
        / 'open_manipulator_x' / 'open_manipulator_x.urdf')
WEEK1 = REPO / 'src' / 'flexcell' / 'flexcell_skills' / 'config' / 'week1.yaml'
MOVE_CFG = REPO / 'src' / 'flexcell' / 'flexcell_skills' / 'config' / 'move_to_pose.yaml'


def sdf_model(root, name):
    for model in root.findall('.//model'):
        if model.get('name') == name:
            return model
    raise AssertionError('model %r missing from SDF' % name)


def model_pose(model):
    return tuple(float(value) for value in model.find('pose').text.split()[:3])


def yaml_number(path, key):
    for line in path.read_text(encoding='utf-8').splitlines():
        stripped = line.strip()
        if stripped.startswith(key + ':'):
            return float(stripped.split(':', 1)[1].strip())
    raise AssertionError('%s missing in %s' % (key, path))


def zone_matches_sdf(cfg, zone_id, model_name):
    zone = cfg['zones'][zone_id]
    model = sdf_model(ET.parse(SDF).getroot(), model_name)
    x, y, z = model_pose(model)
    assert zone['x'] == x and zone['y'] == y
    assert zone['marker_z'] == z
    assert zone['radius'] == float(model.find('.//cylinder/radius').text)
    assert model.find('.//collision') is None, 'zone marker must stay visual-only'


def test_zone_1_matches_sdf(cfg):
    zone_matches_sdf(cfg, 'zone_1', 'zone_1')


def test_zone_2_matches_sdf(cfg):
    zone_matches_sdf(cfg, 'zone_2', 'zone_2')


def test_zone_place_height_matches_week1_yaml(cfg):
    assert cfg['zones']['zone_1']['place_z'] == yaml_number(WEEK1, 'zone_zone_1_z')
    assert cfg['zones']['zone_2']['place_z'] == yaml_number(WEEK1, 'zone_zone_2_z')
    assert cfg['zones']['zone_1']['radius'] == yaml_number(WEEK1, 'zone_zone_1_radius')


def test_workspace_floor_is_above_the_sdf_ground_plane(cfg):
    ground = sdf_model(ET.parse(SDF).getroot(), 'ground_plane')
    ground_z = model_pose(ground)[2]
    assert ground.find('.//plane') is not None
    assert cfg['obstacles'][0]['name'] == 'ground_plane'
    assert cfg['workspace_box']['z'][0] > ground_z
    assert cfg['obstacles'][0]['aabb']['max'][2] == ground_z


def test_object_aabbs_match_sdf_poses_and_sizes(cfg):
    root = ET.parse(SDF).getroot()
    for name in ('target_box_a', 'target_box_b'):
        x, y, z = model_pose(sdf_model(root, name))
        size = [float(v) for v in sdf_model(root, name).find('.//box/size').text.split()]
        obstacle = next(item for item in cfg['obstacles'] if item['name'] == name)
        assert obstacle['aabb']['min'] == [round(x - size[0] / 2, 6),
                                           round(y - size[1] / 2, 6),
                                           round(z - size[2] / 2, 6)]
        assert obstacle['aabb']['max'] == [round(x + size[0] / 2, 6),
                                           round(y + size[1] / 2, 6),
                                           round(z + size[2] / 2, 6)]


def test_zone_marker_aabbs_match_sdf_cylinders(cfg):
    root = ET.parse(SDF).getroot()
    for zone_id in ('zone_1', 'zone_2'):
        x, y, z = model_pose(sdf_model(root, zone_id))
        radius = float(sdf_model(root, zone_id).find('.//cylinder/radius').text)
        length = float(sdf_model(root, zone_id).find('.//cylinder/length').text)
        obstacle = next(item for item in cfg['obstacles'] if item['name'] == zone_id + '_marker')
        assert obstacle['aabb']['min'] == [round(x - radius, 6), round(y - radius, 6), round(z - length / 2, 6)]
        assert obstacle['aabb']['max'] == [round(x + radius, 6), round(y + radius, 6), round(z + length / 2, 6)]
        assert obstacle['collides'] is False


def test_joint_limits_match_urdf(cfg):
    root = ET.parse(URDF).getroot()
    joints = {joint.get('name'): joint for joint in root.findall('joint')}
    for name, spec in cfg['limits']['joints'].items():
        limit = joints[name].find('limit')
        assert spec['lower'] == float(limit.get('lower'))
        assert spec['upper'] == float(limit.get('upper'))
        assert spec['max_velocity'] == float(limit.get('velocity'))
        assert joints[name].get('type') == spec['type']


def test_deadline_and_profile_values_match_yaml(cfg):
    assert cfg['deadline_bounds_ms']['max'] == yaml_number(MOVE_CFG, 'max_deadline_ms')
    assert cfg['deadline_bounds_ms']['default']['move_ee'] == yaml_number(MOVE_CFG, 'default_deadline_ms')
    assert cfg['deadline_bounds_ms']['default']['pick'] == yaml_number(WEEK1, 'default_deadline_ms')
    for name, profile in cfg['limits']['motion_profiles'].items():
        prefix = 'motion_profile_' + name
        assert profile['velocity_scaling'] == yaml_number(MOVE_CFG, prefix + '_max_velocity')
        assert profile['acceleration_scaling'] == yaml_number(MOVE_CFG, prefix + '_max_acceleration')


def test_freshness_and_placement_tolerances_match_yaml(cfg):
    assert cfg['max_world_age_s'] == yaml_number(MOVE_CFG, 'joint_state_max_age_s')
    assert cfg['verification']['pose_reached']['tolerance_m'] == yaml_number(MOVE_CFG, 'position_tolerance_m')
    assert cfg['verification']['object_at_zone']['tolerance_m'] == yaml_number(WEEK1, 'place_tolerance_m')
    assert cfg['trajectory_targets']['pick_hover_m'] == yaml_number(WEEK1, 'approach_hover_m')
    assert cfg['trajectory_targets']['place_hover_m'] == yaml_number(WEEK1, 'release_hover_m')


def test_layout_file_is_the_one_next_to_the_package(cfg):
    assert load_layout()['zones'] == cfg['zones']
