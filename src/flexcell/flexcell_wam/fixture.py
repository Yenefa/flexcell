"""The shadow fixture: hand-written, pinned by hash, NOT model output.

Every value below is traceable to a shipped file (layout.json / week1.yaml) or
to a documented semantic choice. There is no neural inference, no checkpoint
and no learned parameter in this module. ShadowWamBackend replays this fixture
and says so in every chunk it returns.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict

from .types import ActionChunk, WamAction

SOURCE_DISCLAIMER = (
    'SHADOW FIXTURE: hand-written from checked-in layout/config files; '
    'NOT a WAM model, NOT model inference, NOT learned weights.'
)

SHADOW_FIXTURE: Dict[str, Any] = {
    'name': 'shadow_omx_approach_v1',
    'schema_version': 1,
    'disclaimer': SOURCE_DISCLAIMER,
    'provenance': {
        'kind': 'hand_written_fixture',
        'is_model_inference': False,
        'model': None,
        'derived_from': [
            'src/flexcell/flexcell_safety/layout.json:zones.zone_1',
            'src/flexcell/flexcell_skills/config/week1.yaml:pick_server.approach_hover_m=0.22',
            'src/flexcell/flexcell_skills/config/week1.yaml:pick_server.gripper_close_position=-0.011',
        ],
        'author': 'runtime-engineer',
        'created_on': '2026-12-02',
    },
    'instruction_scope': 'put target_box_a into zone_1',
    'frame': 'world',
    'dt_s': 0.1,
    'actions': [
        {
            'index': 0,
            'representation': 'eef_se3',
            'values': [0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0],
            'frame': 'world',
            'dt_s': 0.1,
            'source': 'fixture:shadow_omx_approach_v1[0]:approach_above_target',
            'metadata': {'semantic': 'approach above target_box_a', 'quaternion': 'identity'},
        },
        {
            'index': 1,
            'representation': 'eef_delta_se3',
            'values': [0.0, 0.0, -0.06, 0.0, 0.0, 0.0, 0.0],
            'frame': 'world',
            'dt_s': 0.1,
            'source': 'fixture:shadow_omx_approach_v1[1]:lower_toward_grasp',
            'metadata': {'semantic': 'lower 60 mm in world -Z; no rotation delta'},
        },
        {
            'index': 2,
            'representation': 'gripper_aperture',
            'values': [-0.011],
            'frame': 'gripper_joint',
            'dt_s': 0.1,
            'source': 'fixture:shadow_omx_approach_v1[2]:close_gripper',
            'metadata': {'semantic': 'close gripper; must go through pick/place capability'},
        },
    ],
}

SHADOW_BACKEND_NAME = 'shadow_fixture'


def canonical_json(payload: Any) -> str:
    """Stable byte representation used for the fixture hash."""
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def fixture_sha256() -> str:
    """SHA-256 of the canonical fixture. Changes only when the fixture changes."""
    return hashlib.sha256(canonical_json(SHADOW_FIXTURE).encode('utf-8')).hexdigest()


def shadow_chunk(*, now: float | None = None) -> ActionChunk:
    """Materialise a fresh-but-unchanged action chunk from the pinned fixture."""
    digest = fixture_sha256()
    actions = tuple(WamAction(
        index=int(raw['index']),
        representation=str(raw['representation']),
        values=tuple(float(v) for v in raw['values']),
        frame=str(raw['frame']),
        dt_s=float(raw['dt_s']),
        source=str(raw['source']),
        metadata=dict(raw.get('metadata') or {}),
    ) for raw in SHADOW_FIXTURE['actions'])
    return ActionChunk(
        actions=actions,
        horizon=int(SHADOW_FIXTURE['horizon']) if 'horizon' in SHADOW_FIXTURE else len(actions),
        dt_s=float(SHADOW_FIXTURE['dt_s']),
        frame=str(SHADOW_FIXTURE['frame']),
        source_backend=SHADOW_BACKEND_NAME,
        source_kind='hand_written_fixture',
        instruction=str(SHADOW_FIXTURE['instruction_scope']),
        created_wall_s=float(now if now is not None else time.monotonic()),
        fixture_sha256=digest,
    )
