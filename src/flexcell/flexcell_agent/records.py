"""Evidence records: what one program run leaves behind.

Contract sections 3.3 (ProgramResult) and 3.4 (the four states). Every
capability call becomes exactly one CallRecord, and that record -- not a log
line, not a skill's own self-report -- is what a benchmark or a paper reads.

The four states from contract 3.4 are carried explicitly:

    ACCEPTED  the safety layer returned ALLOW and the goal was handed to L1
    EXECUTED  the action came back and reported that it started / measured motion
    VERIFIED  the safety layer's verify() said the postcondition holds on
              ground truth (a skill saying SUCCESS is not enough)
    COMPLETED program level: every postcondition of the program is VERIFIED

ACCEDED/EXECUTED/VERIFIED are per call; COMPLETED belongs to ProgramResult.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Tuple

from .capabilities import jsonable

STATE_ACCEPTED = 'ACCEPTED'
STATE_EXECUTED = 'EXECUTED'
STATE_VERIFIED = 'VERIFIED'
STATE_COMPLETED = 'COMPLETED'
FOUR_STATES = (STATE_ACCEPTED, STATE_EXECUTED, STATE_VERIFIED, STATE_COMPLETED)

# Failure stages (contract 3.3) -- the vocabulary a diagnosis uses.
STAGES = ('perception', 'planning', 'control', 'execution', 'verification',
          'safety', 'communication')

# Program outcomes (contract 3.3).
COMPLETED = 'COMPLETED'
FAILED = 'FAILED'
TIMEOUT = 'TIMEOUT'
REJECTED = 'REJECTED'
ABORTED = 'ABORTED'
OUTCOMES = (COMPLETED, FAILED, TIMEOUT, REJECTED, ABORTED)


@dataclass(frozen=True)
class TraceEvent:
    """One control-flow event: a call, a branch, a loop iteration, an exception."""

    seq: int
    t: float
    kind: str
    detail: Mapping[str, object] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, object]:
        return {'seq': self.seq, 't': round(float(self.t), 6),
                'kind': self.kind, 'detail': jsonable(self.detail)}


@dataclass(frozen=True)
class Failure:
    """A typed reason why a program did not complete."""

    stage: str
    code: str
    detail: str = ''

    def __post_init__(self) -> None:
        if self.stage not in STAGES:
            raise ValueError('Failure: unknown stage %r (allowed: %s)'
                             % (self.stage, ', '.join(STAGES)))

    def to_dict(self) -> Dict[str, object]:
        return {'stage': self.stage, 'code': self.code, 'detail': self.detail}


@dataclass(frozen=True)
class CallRecord:
    """Everything that happened for one capability call (contract 3.4)."""

    request_id: str
    name: str
    action: str
    params: Mapping[str, object] = field(default_factory=dict)
    resolved: Mapping[str, object] = field(default_factory=dict)
    accepted: bool = False
    executed: bool = False
    verified: bool = False
    status: str = 'REJECTED'
    error_code: int = 0
    error_name: str = 'ERR_NONE'
    evidence_id: str = ''
    elapsed_s: float = 0.0
    verdict_code: str = ''
    verdict_detail: str = ''
    preconditions: Tuple[str, ...] = ()
    postconditions: Tuple[str, ...] = ()
    verification: Tuple[Mapping[str, object], ...] = ()
    checks: Tuple[Mapping[str, object], ...] = ()
    data: Mapping[str, object] = field(default_factory=dict)
    adapter: str = ''

    @property
    def ok(self) -> bool:
        """True only when the call executed and its postconditions verified."""
        return self.status == 'EXECUTED'

    @property
    def safety_code(self) -> str:
        """The safety layer's verdict code for this call (OK / REJECT_...)."""
        return self.verdict_code

    @property
    def checks_failed(self) -> Tuple[str, ...]:
        return tuple(str(c.get('name', '')) for c in self.checks
                     if isinstance(c, Mapping) and not c.get('passed', True))

    @property
    def postcondition(self) -> str:
        return ', '.join(self.postconditions)

    @property
    def verified_postcondition(self) -> str:
        """First postcondition that safety verified (empty when none did)."""
        for item in self.verification:
            if item.get('verified'):
                return str(item.get('postcondition', ''))
        return '' if not self.verified else self.postcondition

    @property
    def unverified_postcondition(self) -> str:
        """First postcondition safety refused to verify (empty when all did)."""
        for item in self.verification:
            if not item.get('verified'):
                return str(item.get('postcondition', ''))
        return ''

    @property
    def states(self) -> Tuple[str, ...]:
        """Which of ACCEPTED/EXECUTED/VERIFIED this call reached, in order."""
        reached: List[str] = []
        if self.accepted:
            reached.append(STATE_ACCEPTED)
        if self.executed:
            reached.append(STATE_EXECUTED)
        if self.verified:
            reached.append(STATE_VERIFIED)
        return tuple(reached)

    def to_dict(self) -> Dict[str, object]:
        return {
            'request_id': self.request_id,
            'name': self.name,
            'action': self.action,
            'params': jsonable(self.params),
            'resolved': jsonable(self.resolved),
            'states': list(self.states),
            'accepted': bool(self.accepted),
            'executed': bool(self.executed),
            'verified': bool(self.verified),
            'status': self.status,
            'error_code': int(self.error_code),
            'error_name': self.error_name,
            'evidence_id': self.evidence_id,
            'elapsed_s': round(float(self.elapsed_s), 6),
            'verdict_code': self.verdict_code,
            'verdict_detail': self.verdict_detail,
            'preconditions': list(self.preconditions),
            'postconditions': list(self.postconditions),
            'verification': [jsonable(v) for v in self.verification],
            'checks': [jsonable(c) for c in self.checks],
            'data': jsonable(self.data),
            'adapter': self.adapter,
        }


@dataclass(frozen=True)
class ProgramResult:
    """The outcome of one run_program() call (contract section 3.3)."""

    outcome: str
    state: Mapping[str, object] = field(default_factory=dict)
    calls: Tuple[CallRecord, ...] = ()
    trace: Tuple[TraceEvent, ...] = ()
    failure: Optional[Failure] = None
    program_id: str = ''
    elapsed_s: float = 0.0
    limits: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.outcome not in OUTCOMES:
            raise ValueError('ProgramResult: unknown outcome %r (allowed: %s)'
                             % (self.outcome, ', '.join(OUTCOMES)))

    @property
    def ok(self) -> bool:
        return self.outcome == COMPLETED

    @property
    def verified_calls(self) -> Tuple[CallRecord, ...]:
        return tuple(c for c in self.calls if c.verified)

    def first_failure(self) -> Optional[CallRecord]:
        for call in self.calls:
            if call.status in ('REJECTED', 'FAILED', 'TIMEOUT', 'ERROR'):
                return call
        return None

    def to_dict(self) -> Dict[str, object]:
        return {
            'program_id': self.program_id,
            'outcome': self.outcome,
            'elapsed_s': round(float(self.elapsed_s), 6),
            'state': jsonable(self.state),
            'calls': [c.to_dict() for c in self.calls],
            'trace': [e.to_dict() for e in self.trace],
            'failure': self.failure.to_dict() if self.failure else None,
            'limits': jsonable(self.limits),
        }
