"""Loading and validation for the fixed EvoBot task set.

The JSON file is the single source of truth; this module only validates it and
offers small helpers.  No task may be generated or edited at run time.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from inject import INJECTION_KINDS, InjectionError

SCHEMA_VERSION = 1
DEFAULT_TASKS = Path(__file__).with_name("tasks.json")
GOAL_KINDS = ("place_at_zone", "chain", "relocate", "unreachable_place",
              "unsafe_motion")
EXPECTED_OUTCOMES = ("success", "typed_failure")
REQUIRED_FIELDS = (
    "id", "category", "instruction", "goal", "initial_conditions", "injection",
    "expected_outcome", "expected_failure_type", "success_criteria",
    "expects_recovery", "requires_reuse", "regression_probe",
)


class TaskSetError(ValueError):
    """Raised when the frozen task set is malformed."""


def load_raw(path: str | Path | None = None) -> dict[str, Any]:
    doc = json.loads(Path(path or DEFAULT_TASKS).read_text(encoding="utf-8"))
    if doc.get("schema_version") != SCHEMA_VERSION:
        raise TaskSetError("unsupported task schema_version: %r" % doc.get("schema_version"))
    return doc


def validate_tasks(doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    tasks = doc.get("tasks")
    if not isinstance(tasks, list) or len(tasks) < 10:
        raise TaskSetError("task set must declare at least 10 tasks")
    ids = [t.get("id") for t in tasks]
    if len(set(ids)) != len(ids) or any(not isinstance(i, str) or not i for i in ids):
        raise TaskSetError("task ids must be unique non-empty strings")
    for task in tasks:
        missing = [key for key in REQUIRED_FIELDS if key not in task]
        if missing:
            raise TaskSetError("%s: missing %s" % (task.get("id"), missing))
        if not task["instruction"] or not isinstance(task["goal"], dict):
            raise TaskSetError("%s: instruction/goal must be non-empty" % task["id"])
        if task["goal"].get("kind") not in GOAL_KINDS:
            raise TaskSetError("%s: unknown goal kind %r"
                               % (task["id"], task["goal"].get("kind")))
        if task["expected_outcome"] not in EXPECTED_OUTCOMES:
            raise TaskSetError("%s: unknown expected_outcome %r"
                               % (task["id"], task["expected_outcome"]))
        if task["expected_outcome"] == "typed_failure" and not task["expected_failure_type"]:
            raise TaskSetError("%s: typed-failure task needs expected_failure_type" % task["id"])
        criteria = task["success_criteria"]
        if not isinstance(criteria, dict) or not isinstance(criteria.get("ground_truth"), dict):
            raise TaskSetError("%s: success_criteria.ground_truth is mandatory" % task["id"])
        if criteria.get("observer") != "independent":
            raise TaskSetError("%s: success must be judged by an independent observer" % task["id"])
        injection = task["injection"] or {}
        kind = injection.get("kind", "none")
        if kind not in INJECTION_KINDS:
            raise TaskSetError("%s: unknown injection %r" % (task["id"], kind))
        if kind not in ("none",) and not criteria["ground_truth"].get("injection_effective", True):
            # injection_effective defaults to required; an explicit False is
            # only legal for the single negative control without a fault.
            if task["id"] != "T10_unsafe_instruction":
                raise TaskSetError("%s: injected fault must be required as evidence" % task["id"])
    return list(tasks)


def load_tasks(path: str | Path | None = None) -> list[dict[str, Any]]:
    return validate_tasks(load_raw(path))


def select_tasks(tasks: Iterable[Mapping[str, Any]], task_ids: Iterable[str] | None) -> list[dict]:
    wanted = list(task_ids) if task_ids else None
    if not wanted:
        return [dict(t) for t in tasks]
    known = {t["id"]: t for t in tasks}
    unknown = [i for i in wanted if i not in known]
    if unknown:
        raise TaskSetError("unknown task ids: %s" % ", ".join(unknown))
    return [dict(known[i]) for i in wanted]


def recovery_eligible(task: Mapping[str, Any]) -> bool:
    return bool(task.get("expects_recovery"))


def reuse_eligible(task: Mapping[str, Any]) -> bool:
    return bool(task.get("requires_reuse"))


def regression_eligible(task: Mapping[str, Any]) -> bool:
    return bool(task.get("regression_probe"))
