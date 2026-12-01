"""Episode record: everything one program run leaves behind, in one object.

The record is the only input the diagnoser, the retainer and the benchmark are
allowed to read. Nothing is inferred from logs or from free text.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

EPISODE_SCHEMA_VERSION = 1

# Failure stages, in the order the diagnoser tries them. A stage names the part
# of the stack that must be repaired; it is not a severity.
STAGES = (
    'authoring',       # the program never compiled / was rejected by the AST gate
    'safety',          # the independent layer refused the request
    'perception',      # world state missing, stale or wrong
    'planning',        # IK / motion planning could not produce a plan
    'control',         # the controller rejected or failed a trajectory
    'execution',       # motion ran but the physical result is wrong
    'verification',    # execution looked fine but the postcondition is false
    'communication',   # action server unavailable / transport / timeout
    'budget',          # a declared limit (calls, wall time, retries) was hit
    'unknown',
)


@dataclass
class CallRecord:
    """One capability call as the broker reported it."""
    seq: int
    capability: str
    params: Dict[str, Any] = field(default_factory=dict)
    accepted: bool = False
    executed: bool = False
    verified: bool = False
    status: str = 'ERROR'
    error_code: int = 0
    error_name: str = ''
    detail: str = ''
    elapsed_s: float = 0.0
    evidence_id: str = ''
    safety_code: str = ''
    checks_failed: List[str] = field(default_factory=list)
    data: Dict[str, Any] = field(default_factory=dict)
    postconditions: List[str] = field(default_factory=list)
    verification: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in ('SUCCEEDED', 'VERIFIED', 'EXECUTED') and self.error_code == 0


@dataclass
class Episode:
    program_id: str
    task_id: str
    arm: str                              # 'A' | 'B' | 'C'
    source_sha256: str
    source: str = ''
    outcome: str = 'FAILED'               # COMPLETED | FAILED | TIMEOUT | REJECTED | ABORTED
    state: Dict[str, Any] = field(default_factory=dict)
    calls: List[CallRecord] = field(default_factory=list)
    verified_postconditions: List[str] = field(default_factory=list)
    unverified_postconditions: List[str] = field(default_factory=list)
    self_reported_success: bool = False    # what the program/executor claims
    independent_success: bool = False      # what the safety layer measured
    failure_stage: str = 'unknown'
    failure_code: str = ''
    failure_detail: str = ''
    author_mode: str = 'template'          # template | llm | template_fallback
    llm_calls: int = 0
    tokens: int = 0
    started_wall: float = field(default_factory=time.time)
    wall_s: float = 0.0
    sim_s: float = 0.0
    evidence_dir: str = ''
    notes: List[str] = field(default_factory=list)

    def add_call(self, record: CallRecord) -> None:
        self.calls.append(record)

    @property
    def motion_calls(self) -> List[CallRecord]:
        return [c for c in self.calls if c.capability in ('pick', 'place', 'move_ee')]

    @property
    def rejected_calls(self) -> List[CallRecord]:
        return [c for c in self.calls if c.safety_code not in ('', 'OK')]

    def to_dict(self) -> Dict[str, Any]:
        payload = asdict(self)
        payload['schema_version'] = EPISODE_SCHEMA_VERSION
        return payload

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> 'Episode':
        payload = dict(payload)
        payload.pop('schema_version', None)
        calls = [CallRecord(**c) for c in payload.pop('calls', [])]
        episode = cls(**payload)
        episode.calls = calls
        return episode

    def write(self, directory: Path) -> Path:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / ('episode_%s.json' % self.program_id)
        path.write_text(json.dumps(self.to_dict(), indent=2, sort_keys=True))
        return path


def source_digest(source: str) -> str:
    return hashlib.sha256(source.encode('utf-8')).hexdigest()


def read_episodes(paths) -> List[Episode]:
    episodes = []
    for path in paths:
        path = Path(path)
        for line in path.read_text().splitlines():
            line = line.strip()
            if line:
                episodes.append(Episode.from_dict(json.loads(line)))
    return episodes
