"""L2 must stay independent of the agent and free of import-time ROS."""
import ast
from pathlib import Path

import pytest

from flexcell_safety import model

PACKAGE = Path(__file__).resolve().parents[1]


def python_files():
    return sorted(PACKAGE.glob('*.py')) + sorted((PACKAGE / 'test').glob('*.py'))


def test_no_module_imports_flexcell_agent():
    offenders = []
    for path in python_files():
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or '']
            for name in names:
                if name == 'flexcell_agent' or name.startswith('flexcell_agent.'):
                    offenders.append((path.name, name))
    assert offenders == [], offenders


def test_no_module_level_ros_imports():
    offenders = []
    for path in python_files():
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        for node in tree.body:
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or '']
            for name in names:
                if name.split('.')[0] in {'rclpy', 'rosidl_runtime_py', 'geometry_msgs',
                                          'flexcell_interfaces'}:
                    offenders.append((path.name, name))
    assert offenders == [], offenders


def test_ros_adapter_has_no_ros_import_at_all():
    tree = ast.parse((PACKAGE / 'ros_adapter.py').read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name.split('.')[0] not in {'rclpy', 'flexcell_interfaces'}
                       for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            assert (node.module or '').split('.')[0] not in {'rclpy', 'flexcell_interfaces'}


def test_frozen_model_field_names_unchanged():
    from dataclasses import fields
    assert [f.name for f in fields(model.ActionRequest)] == [
        'capability', 'resolved', 'request_id', 'program_id', 'simulated_s', 'backend']
    assert [f.name for f in fields(model.WorldSnapshot)] == [
        'revision', 'age_s', 'objects', 'robot', 'carry_object', 'source']
    assert [f.name for f in fields(model.CheckRecord)] == [
        'name', 'passed', 'observed', 'limit', 'reason']
    assert [f.name for f in fields(model.VerificationResult)] == [
        'verified', 'postcondition', 'measured', 'tolerance_m', 'evidence_id', 'reason', 'samples']
