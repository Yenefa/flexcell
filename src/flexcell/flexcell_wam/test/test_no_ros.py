"""No ROS import, pinned fixture hash, and the no-inference claim."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

from flexcell_wam.backends import HttpWamBackend, MockWamBackend, ShadowWamBackend
from flexcell_wam.fixture import SHADOW_FIXTURE, canonical_json, fixture_sha256

PINNED_SHADOW_SHA256 = 'ddac8151dca3d12cfa7d18da83a27625d4edc48800fe0d438ecf0d53caf6adb8'

PACKAGE = Path(__file__).resolve().parents[1]          # src/flexcell/flexcell_wam
REPO = Path(__file__).resolve().parents[4]             # repository root
SCRIPTS = REPO / 'scripts' / 'wam'
FORBIDDEN_PREFIXES = ('rclpy', 'geometry_msgs', 'flexcell_interfaces',
                      'action_msgs', 'rcl_interfaces', 'sensor_msgs')


def python_files(root: Path):
    return sorted(path for path in root.rglob('*.py') if '__pycache__' not in str(path))


def imported_modules(path: Path, top_level_only: bool = False):
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    nodes = tree.body if top_level_only else ast.walk(tree)
    modules = []
    for node in nodes:
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    return modules


def test_package_and_scripts_never_import_ros():
    package_files = python_files(PACKAGE)
    script_files = python_files(SCRIPTS)
    assert package_files and script_files, 'expected to scan the package and scripts'
    offenders = []
    # The adapter package must never import ROS, not even lazily.
    for path in package_files:
        for module in imported_modules(path):
            if module.split('.')[0] in FORBIDDEN_PREFIXES:
                offenders.append('%s: %s' % (path.name, module))
    # Live integration scripts may import ROS lazily inside main(); only
    # module-level imports would break the no-ROS-on-import property.
    for path in script_files:
        for module in imported_modules(path, top_level_only=True):
            if module.split('.')[0] in FORBIDDEN_PREFIXES:
                offenders.append('%s: %s' % (path.name, module))
    assert offenders == [], 'ROS imports are forbidden in the WAM adapter: %s' % offenders


def test_importing_the_adapter_does_not_pull_in_rclpy():
    code = (
        'import sys, flexcell_wam.backends, flexcell_wam.bridge, flexcell_wam.fixture,'
        ' flexcell_wam.projection, flexcell_wam.types;'
        ' loaded = sorted(name for name in sys.modules if name.split(".")[0] == "rclpy");'
        ' assert not loaded, loaded; print("clean")'
    )
    env = dict(os.environ)
    env['PYTHONPATH'] = str(Path(__file__).resolve().parents[2])
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env)
    assert result.returncode == 0, result.stderr
    assert 'clean' in result.stdout


def test_fixture_hash_is_pinned():
    assert fixture_sha256() == PINNED_SHADOW_SHA256
    assert len(fixture_sha256()) == 64


def test_fixture_hash_changes_when_a_value_changes():
    mutated = json.loads(canonical_json(SHADOW_FIXTURE))
    mutated['actions'][0]['values'][0] = 0.19
    import hashlib
    digest = hashlib.sha256(canonical_json(mutated).encode('utf-8')).hexdigest()
    assert digest != PINNED_SHADOW_SHA256


def test_fixture_declares_itself_as_non_inference():
    provenance = SHADOW_FIXTURE['provenance']
    assert provenance['is_model_inference'] is False
    assert provenance['model'] is None
    assert provenance['kind'] == 'hand_written_fixture'
    assert 'NOT model inference' in SHADOW_FIXTURE['disclaimer']


def test_every_backend_reports_no_inference():
    assert ShadowWamBackend().capabilities()['inference'] is False
    assert MockWamBackend().capabilities()['inference'] is False
    assert HttpWamBackend('http://127.0.0.1:9/actions').capabilities()['inference'] is False
