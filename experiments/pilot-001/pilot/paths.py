"""Make the real contract package importable outside a colcon install.

The pilot task templates copy "contracts/composite.py" out of the package
("pilot/tasks.py" writes it as "gate/composite_contract.py") and run it in a
child process. That file imports "flexcell_skills.contracts.contact_task" by
absolute package name, which resolves in a deployment because colcon has put
"flexcell_skills" on PYTHONPATH - but not in a bare checkout, where the child
sees only the task workspace on sys.path.

This helper reproduces what a deployment already provides. It never changes the
contract itself: "composite.py" is hash-frozen by
"experiments/physical_capabilities/t08_*/source_freeze.json", so the import
path is the thing to fix, not the file.

Subprocesses inherit PYTHONPATH from os.environ, which is why this sets both
sys.path (for in-process imports) and the environment variable (for the copied
contract and the judge).
"""
import os
import sys
from pathlib import Path

# <repo>/src/flexcell/flexcell_skills holds the "flexcell_skills" package.
PACKAGE_ROOT = (Path(__file__).resolve().parents[3]
                / "src" / "flexcell" / "flexcell_skills")


def ensure_contract_package_importable():
    """Put the contract package on sys.path and PYTHONPATH. Idempotent.

    Returns the package root, or None when it is not there (an installed
    deployment does not need it, and must not be given a stale source path).
    """
    root = PACKAGE_ROOT
    if not (root / "flexcell_skills" / "contracts").is_dir():
        return None
    entry = str(root)
    if entry not in sys.path:
        sys.path.insert(0, entry)
    parts = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]
    if entry not in parts:
        os.environ["PYTHONPATH"] = os.pathsep.join([entry] + parts)
    return root
