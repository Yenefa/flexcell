"""Contract tests: frames, timestamps, provenance, horizon, representation."""

from __future__ import annotations

import json
import math
import time

import pytest

from flexcell_wam.errors import WamContractError
from flexcell_wam.types import (
    EEF_DELTA_SE3, EEF_SE3, EEF_SE3_RPY, GRIPPER_APERTURE, JOINT_POSITIONS,
    WORLD_FRAME, ActionChunk, Observation, WamAction,
)

from .conftest import make_world


def make_action(index=0, representation=EEF_SE3, values=(0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0),
                frame=WORLD_FRAME, dt_s=0.1, **kwargs):
    return WamAction(index=index, representation=representation, values=tuple(values),
                     frame=frame, dt_s=dt_s, source='test[%d]' % index, **kwargs)


def make_chunk(actions=None, **kwargs):
    actions = tuple(actions or (make_action(),))
    defaults = dict(horizon=len(actions), dt_s=actions[0].dt_s, frame=WORLD_FRAME,
                    source_backend='shadow_fixture', source_kind='hand_written_fixture',
                    instruction='put target_box_a into zone_1')
    defaults.update(kwargs)
    return ActionChunk(actions=actions, **defaults)


def test_observation_requires_instruction():
    with pytest.raises(WamContractError):
        Observation(world=make_world(), instruction='   ')


def test_observation_rejects_unknown_frame():
    with pytest.raises(WamContractError):
        Observation(world=make_world(), instruction='x', frame='somewhere')


def test_observation_requires_provenance_map():
    with pytest.raises(WamContractError):
        Observation(world=make_world(), instruction='x', source={})


def test_observation_rejects_negative_timestamp():
    with pytest.raises(WamContractError):
        Observation(world=make_world(), instruction='x', captured_wall_s=-1.0)


def test_observation_rejects_stale_world_snapshot():
    observation = Observation(world=make_world(age_s=5.0), instruction='x',
                              captured_wall_s=time.monotonic())
    with pytest.raises(WamContractError):
        observation.validate_fresh(max_age_s=1.0)


def test_observation_rejects_stale_wall_clock():
    observation = Observation(world=make_world(), instruction='x',
                              captured_wall_s=time.monotonic() - 10.0)
    with pytest.raises(WamContractError):
        observation.validate_fresh(max_age_s=1.0)


def test_observation_to_dict_is_json_serialisable(observation):
    payload = observation.to_dict()
    text = json.dumps(payload)
    assert 'objects' in payload and 'target_box_a' in payload['objects']
    assert payload['frame'] == WORLD_FRAME
    assert isinstance(text, str)


def test_observation_exposes_robot_state(observation):
    assert observation.robot is not None
    assert len(observation.robot.ee_position) == 3


@pytest.mark.parametrize('representation,values', [
    (EEF_SE3, (0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0)),
    (EEF_SE3_RPY, (0.18, 0.0, 0.24, 0.0, 0.0, 0.0)),
    (EEF_DELTA_SE3, (0.0, 0.0, -0.06, 0.0, 0.0, 0.0, 0.0)),
    (JOINT_POSITIONS, (0.0, -0.6, 1.2, 0.0)),
    (GRIPPER_APERTURE, (-0.011,)),
])
def test_representation_value_lengths(representation, values):
    action = make_action(representation=representation, values=values)
    assert action.representation == representation


@pytest.mark.parametrize('representation,values', [
    (EEF_SE3, (0.18, 0.0, 0.24, 0.0, 0.0, 0.0)),
    (EEF_SE3_RPY, (0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 0.0)),
    (GRIPPER_APERTURE, (-0.011, 0.02)),
])
def test_wrong_value_length_is_a_contract_error(representation, values):
    with pytest.raises(WamContractError):
        make_action(representation=representation, values=values)


def test_unknown_representation_is_rejected():
    with pytest.raises(WamContractError):
        make_action(representation='eef_twist_6dof', values=(0.0,) * 6)


def test_non_finite_values_are_rejected():
    with pytest.raises(WamContractError):
        make_action(values=(math.nan, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0))


def test_action_requires_an_explicit_frame():
    with pytest.raises(WamContractError):
        make_action(frame='')


def test_action_requires_a_source():
    with pytest.raises(WamContractError):
        WamAction(index=0, representation=EEF_SE3,
                  values=(0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0),
                  frame=WORLD_FRAME, dt_s=0.1, source='')


def test_horizon_must_match_actions():
    with pytest.raises(WamContractError):
        make_chunk(horizon=5)


def test_chunk_dt_must_be_positive():
    with pytest.raises(WamContractError):
        make_chunk(dt_s=0.0)


def test_action_dt_must_match_chunk_dt():
    action = make_action(dt_s=0.2)
    with pytest.raises(WamContractError):
        make_chunk(actions=(action,), dt_s=0.1)


def test_chunk_requires_provenance():
    with pytest.raises(WamContractError):
        make_chunk(source_kind='')


def test_action_indices_must_be_contiguous():
    with pytest.raises(WamContractError):
        make_chunk(actions=(make_action(index=1),))


def test_chunk_dict_round_trip():
    chunk = make_chunk()
    again = ActionChunk.from_dict(chunk.to_dict())
    assert again.to_dict() == chunk.to_dict()


def test_chunk_from_dict_requires_fields():
    payload = make_chunk().to_dict()
    payload.pop('source_backend')
    with pytest.raises(WamContractError):
        ActionChunk.from_dict(payload)
