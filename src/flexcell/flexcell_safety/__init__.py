"""Independent safety and verification layer (L2).

No module here may import flexcell_agent: the agent proposes, this package
adjudicates. See docs/evolution/ARCHITECTURE.md.

Rule-based admission plus ground-truth recheck, NOT formal verification and
NOT a defence against a malicious program.
"""
from .model import (
    ActionRequest, CheckRecord, ObjectState, RobotSnapshot, RobotLimits,
    VerificationResult, Verdict, WorldSnapshot, SCHEMA_VERSION,
)
from .layer import SafetyLayer
from .audit import AuditRecorder, FIELDS as AUDIT_FIELDS
from .layout import load_layout, validate_layout

__all__ = [
    'SCHEMA_VERSION', 'ActionRequest', 'CheckRecord', 'ObjectState',
    'RobotSnapshot', 'RobotLimits', 'VerificationResult', 'Verdict',
    'WorldSnapshot', 'SafetyLayer', 'AuditRecorder', 'AUDIT_FIELDS',
    'load_layout', 'validate_layout',
]
