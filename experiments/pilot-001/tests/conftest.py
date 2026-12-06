"""Pilot test environment: the copied contract needs the package importable.

Without this, the eight tests that execute a task template fail with
"ModuleNotFoundError: No module named 'flexcell_skills'", because
"pilot/tasks.py" copies "contracts/composite.py" out of the package and the
copy still imports by absolute package name. CI runs pytest without sourcing a
colcon install, so the package is not on the child's path.

See "pilot/paths.py" for why the contract file itself is not the thing to
change (it is hash-frozen).
"""
import sys
from pathlib import Path

# "pilot" is a sibling of this directory; pytest only puts "tests" on the path.
HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from pilot.paths import ensure_contract_package_importable

ensure_contract_package_importable()
