"""Append-only JSONL audit trail for L2 decisions.

One record per admit() verdict and one per verify() result, with a fixed field
schema so SAFETY_AUDIT.md and the benchmark can reuse the same rows. Logging is
best effort: an I/O error is recorded in the row itself and never changes a
verdict or raises into the caller.
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Mapping

from .model import SCHEMA_VERSION, VerificationResult, Verdict

FILENAME = 'safety_audit.jsonl'
FIELDS = (
    'schema_version', 'event', 'ts_wall', 'request_id', 'program_id',
    'capability', 'backend', 'simulated_s', 'allowed', 'code', 'postcondition',
    'verified', 'reason', 'checks', 'measured', 'tolerance_m', 'evidence_id',
    'object_name', 'zone', 'layout_sha256', 'write_error',
)


def _json_safe(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def empty_row(event: str) -> dict[str, Any]:
    """A row with every fixed field present, so column sets never drift."""
    row = {name: None for name in FIELDS}
    row['schema_version'] = SCHEMA_VERSION
    row['event'] = event
    row['ts_wall'] = time.time()
    return row


class AuditRecorder:
    """Append JSON lines to <out>/safety_audit.jsonl."""

    def __init__(self, out: str | Path, *, filename: str = FILENAME,
                 clock: Callable[[], float] | None = None,
                 layout_sha256: str | None = None) -> None:
        self.directory = Path(out)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / filename
        self.clock = clock or time.time
        self.layout_sha256 = layout_sha256

    def record(self, row: Mapping[str, Any]) -> dict[str, Any]:
        complete = empty_row(str(row.get('event', 'unknown')))
        complete.update({name: _json_safe(row.get(name)) for name in FIELDS})
        complete['ts_wall'] = float(self.clock())
        try:
            with self.path.open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(complete, sort_keys=True, allow_nan=False) + chr(10))
        except OSError as exc:
            complete['write_error'] = '%s: %s' % (type(exc).__name__, exc)
        return complete

    def record_admit(self, verdict: Verdict, req: Any, *,
                     layout_digest: str | None = None) -> dict[str, Any]:
        row = empty_row('admit')
        row.update({
            'request_id': getattr(req, 'request_id', None),
            'program_id': getattr(req, 'program_id', None),
            'capability': getattr(req, 'capability', None),
            'backend': getattr(req, 'backend', None),
            'simulated_s': getattr(req, 'simulated_s', None),
            'allowed': verdict.allowed,
            'code': verdict.code,
            'reason': verdict.detail,
            'checks': [asdict(record) for record in verdict.checks],
            'layout_sha256': layout_digest or self.layout_sha256,
        })
        return self.record(row)

    def record_verification(self, result: VerificationResult, *,
                            object_name: str | None = None, zone: str | None = None,
                            layout_digest: str | None = None) -> dict[str, Any]:
        row = empty_row('verify')
        row.update({
            'postcondition': result.postcondition,
            'verified': result.verified,
            'reason': result.reason,
            'measured': dict(result.measured),
            'tolerance_m': result.tolerance_m,
            'evidence_id': result.evidence_id,
            'object_name': object_name,
            'zone': zone,
            'layout_sha256': layout_digest or self.layout_sha256,
        })
        return self.record(row)

    @staticmethod
    def read_rows(path: str | Path) -> list[dict[str, Any]]:
        """Read back an audit file (used by tests, docs and the benchmark)."""
        rows: list[dict[str, Any]] = []
        source = Path(path)
        if not source.exists():
            return rows
        with source.open('r', encoding='utf-8') as handle:
            for line in handle:
                if line.strip():
                    rows.append(json.loads(line))
        return rows
