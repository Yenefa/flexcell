"""Skill lifecycle store: Candidate -> Validated -> Promoted -> Deprecated/Revoked.

A retained skill is a (task pattern, program template, spec) triple plus the
evidence that made it. Promotion requires independent verification evidence and
a passing regression battery; nothing is promoted because a program said so.

Every record keeps its rollback path: the previous version number and the spec
that produced it, so a bad promotion can be undone without archaeology.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

STATES = ("CANDIDATE", "VALIDATED", "PROMOTED", "DEPRECATED", "REVOKED")


@dataclass
class SkillRecord:
    skill_id: str
    task_pattern: str                 # stable key, e.g. "pick_place_single"
    spec: Dict[str, Any]
    program_template: str = ""
    state: str = "CANDIDATE"
    version: int = 1
    origin_episode: str = ""          # program_id of the episode that produced it
    preconditions: List[str] = field(default_factory=list)
    postconditions: List[str] = field(default_factory=list)
    failure_types: List[str] = field(default_factory=list)
    successes: int = 0
    failures: int = 0
    evidence: List[str] = field(default_factory=list)
    independent_verified: bool = False
    regression_passed: bool = False
    supersedes: Optional[int] = None
    created_wall: float = field(default_factory=time.time)
    updated_wall: float = field(default_factory=time.time)
    notes: List[str] = field(default_factory=list)

    @property
    def success_rate(self) -> Optional[float]:
        total = self.successes + self.failures
        return None if total == 0 else self.successes / total


class SkillStore:
    """Append-only JSON store. A promotion writes a NEW record at version n+1;
    the old record is never edited, so the rollback path is literally the
    previous line of the file."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text("")

    # -- read ---------------------------------------------------------
    def all(self) -> List[SkillRecord]:
        rows = []
        for line in self.path.read_text().splitlines():
            line = line.strip()
            if line:
                rows.append(SkillRecord(**json.loads(line)))
        return rows

    def latest(self, task_pattern: str) -> Optional[SkillRecord]:
        rows = [r for r in self.all() if r.task_pattern == task_pattern]
        # A state transition appends a copy at the SAME version, so the version
        # alone is not unique: the last write wins.
        return max(rows, key=lambda r: (r.version, r.updated_wall)) if rows else None

    def promoted(self, task_pattern: str) -> Optional[SkillRecord]:
        rows = [r for r in self.all()
                if r.task_pattern == task_pattern and r.state == "PROMOTED"]
        return max(rows, key=lambda r: (r.version, r.updated_wall)) if rows else None

    # -- write --------------------------------------------------------
    def _append(self, record: SkillRecord) -> SkillRecord:
        record.updated_wall = time.time()
        with self.path.open("a") as handle:
            handle.write(json.dumps(asdict(record), sort_keys=True) + "\n")
        return record

    def register_candidate(self, task_pattern: str, spec: Dict[str, Any],
                           program_template: str, origin_episode: str,
                           evidence: List[str]) -> SkillRecord:
        previous = self.latest(task_pattern)
        version = 1 if previous is None else previous.version + 1
        record = SkillRecord(
            skill_id="%s-v%d" % (task_pattern, version),
            version=version,
            task_pattern=task_pattern,
            spec=dict(spec),
            program_template=program_template,
            origin_episode=origin_episode,
            evidence=list(evidence),
            successes=1,
            independent_verified=bool(spec.get("_independent_verified", False)),
            supersedes=None if previous is None else previous.version,
        )
        return self._append(record)

    def promote(self, record: SkillRecord, *, regression_passed: bool,
                evidence: List[str]) -> SkillRecord:
        if record.state == "REVOKED":
            raise ValueError("a revoked skill cannot be promoted")
        if not record.independent_verified:
            raise ValueError("promotion requires independent verification evidence")
        if not regression_passed:
            raise ValueError("promotion requires a passing regression battery")
        promoted = SkillRecord(**asdict(record))
        promoted.state = "PROMOTED"
        promoted.independent_verified = True
        promoted.regression_passed = True
        promoted.evidence = list(record.evidence) + list(evidence)
        return self._append(promoted)

    def revoke(self, record: SkillRecord, reason: str) -> SkillRecord:
        revoked = SkillRecord(**asdict(record))
        revoked.state = "REVOKED"
        revoked.notes = list(record.notes) + ["revoked: " + reason]
        return self._append(revoked)

    def rollback(self, task_pattern: str) -> Optional[SkillRecord]:
        """Return the previous version and mark the newest as DEPRECATED."""
        rows = sorted([r for r in self.all() if r.task_pattern == task_pattern],
                      key=lambda r: r.version)
        if len(rows) < 2:
            return None
        current = rows[-1]
        if current.state != "DEPRECATED":
            deprecated = SkillRecord(**asdict(current))
            deprecated.state = "DEPRECATED"
            deprecated.notes = list(current.notes) + ["rolled back"]
            self._append(deprecated)
        return rows[-2]
