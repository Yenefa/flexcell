"""Bind a metrics report to the files that the scenario runner actually recorded.

This reader does not grant smoke or baseline admission. A measured failure
belongs in the descriptive denominator; a broken harness or incomplete plan
invalidates the aggregate. The caller can still preview the intact records.
"""

import hashlib
from pathlib import Path

from flexcell_skills.contracts.benchmark_protocol import check_scenario_execution, load_protocol
from flexcell_skills.contracts.receipt_json import loads, same_typed
from flexcell_skills.contracts.routing_audit import audit_routing_episode
from flexcell_skills.contracts.smoke_window import make_batch_plan


class EpisodeSource(dict):
    """The source digest is not a field supplied by the episode itself."""

    def __init__(self, record, digest, binding):
        super().__init__(record)
        self.sha256 = digest
        self.binding = binding


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _match(record, expected, label):
    for key, value in expected.items():
        _require(key in record and same_typed(record[key], value),
                 '%s: %s mismatch' % (label, key))


def _check_plan(path, batch, rows, protocol, digest):
    _require(not path.is_symlink() and path.resolve().parent == batch.parent / 'batch_plans',
             'invalid batch plan path')
    raw = path.read_bytes()
    plan = loads(raw.decode('utf-8'))
    counts, order = plan['counts'], plan['scenario_order']
    _require(isinstance(counts, dict) and isinstance(order, list) and
             all(type(n) is int and 0 < n <= len(rows) for n in counts.values()) and
             len(order) == len(counts) and sum(counts.values()) == len(rows),
             'incomplete or extra rows for predeclared plan')
    identity = plan['deployment_identity']
    deployment = None
    if plan['policy'] == 'hybrid':
        _require(isinstance(identity, dict) and identity.get('runtime_fingerprint'),
                 'missing hybrid deployment identity')
        deployment = dict(runtime_fingerprint=identity['runtime_fingerprint'],
                          threshold=identity['threshold'],
                          active_backends={'fast': identity['fast']})
    expected = make_batch_plan(batch.stem, [(key, counts[key]) for key in order],
                               plan['policy'], plan['stage'], plan['seed'],
                               protocol, digest, deployment)
    _require(same_typed(expected, plan), 'batch plan differs from protocol or schedule')
    plan_sha = hashlib.sha256(raw).hexdigest()
    for index, (row, slot) in enumerate(zip(rows, expected['schedule']), 1):
        bound = dict(slot, batch_plan_sha256=plan_sha, batch_id=batch.stem,
                     policy=plan['policy'], stage=plan['stage'],
                     protocol_id=protocol['protocol_id'], protocol_sha256=digest,
                     protocol_version=protocol['protocol_version'])
        if deployment:
            bound['runtime_fingerprint'] = deployment['runtime_fingerprint']
        _match(row, bound, 'plan row %d' % index)
    return deployment


def _locate(batch, store, row):
    _require(not row.get('harness_error') and row.get('outcome') != 'HARNESS_ERROR',
             'HARNESS_ERROR is not a graded attempt')
    source = row.get('episode')
    _require(isinstance(source, str) and source, 'missing episode')
    ref = Path(source)
    _require(ref.suffix == '.json' and '..' not in ref.parts, 'invalid episode path')
    # Current 94 batches carry basenames. Never follow an archived absolute
    # machine path when a portable basename is present.
    if 'episode_relative' in row:
        relative = row['episode_relative']
        _require(relative == ref.name and '\\' not in relative, 'invalid episode_relative')
        return batch.parent / relative
    # An explicit --store relocates legacy basenames. Otherwise a summary can
    # refer only to its own directory or its adjacent episodes/ directory.
    if store is not None:
        return store / ref.name
    trusted = (batch.parent, batch.parent / 'episodes')
    for path in (ref, batch.parent / ref):
        if path.absolute().parent in trusted and path.resolve().parent in trusted:
            return path
    raise ValueError('unbound legacy path; pass --store with the episode directory')


def _check_single_target(spec, record):
    # The native scenario is always pick_place_v1, even for ordinary
    # single-object tasks. A summary label cannot turn a different pose
    # or object into the frozen S4 challenge.
    first = record['steps'][0]['policy_input']
    _match(first['goal'], {'assignments': [[spec['object'], 'task_place']]}, 'task goal')
    found = False
    for step in record['steps']:
        view = step['policy_input']['world_state_canonical']
        if view is None:
            continue
        destinations = [zone for zone in loads(view)['world_state']['zones']
                        if zone['id'] == 'task_place']
        _require(len(destinations) == 1, 'missing or ambiguous task_place')
        center = destinations[0]['center']
        _require(same_typed([center[axis] for axis in 'xyz'], spec['pose']),
                 'task pose differs from declared scenario')
        found = True
    _require(found, 'no observed task_place')


def _bind(row, record, spec, planned, deployment):
    scene = spec.get('scenario', 'pick_place_v1')
    _require(record.get('scenario_id') == scene, 'scenario does not match episode')
    if spec['kind'] == 'task':
        _check_single_target(spec, record)
    final = record['final_state']
    marker = record.get('benchmark_protocol') or {}
    fields = dict(episode_sha256=record.sha256, evidence_id=final.get('evidence_id'),
                  runtime_fingerprint=record.get('runtime_fingerprint'),
                  protocol_id=marker.get('id'), protocol_sha256=marker.get('sha256'),
                  protocol_version=marker.get('version'), policy=record['policy']['name'],
                  outcome={'0': 'SUCCEEDED', '1': 'FAILED', '2': 'CANCELED'}[final['outcome']],
                  expected=spec['expect'])
    if planned:
        _require(fields['evidence_id'] and isinstance(fields['runtime_fingerprint'], str)
                 and fields['runtime_fingerprint'] and 'episode_relative' in row,
                 'incomplete native binding')
    exercised, _ = check_scenario_execution(spec, record)
    _require(exercised, 'declared scenario was not exercised')
    fields.update(rc=0 if final['outcome'] == '0' else 1, scenario_exercised=True)
    # These optional diagnostics, when present, must agree even if a
    # previous report marked replay_ok. The caller reruns policy replay.
    if 'reset_rc' in row:
        fields['reset_rc'] = 0
    if 'model_decisions' in row:
        fields['model_decisions'] = sum(
            (step['policy_output'].get('policy_trace') or {}).get('source') in ('jev', 'llm')
            for step in record['steps'])
    if deployment:
        routing = audit_routing_episode(record, deployment)
        _require(routing['ok'], 'native routing audit failed')
        fields['routing_audit'] = routing
    _match(row, {k: v for k, v in fields.items() if planned or k in row}, 'native episode')


_BAD_SOURCE = (OSError, ValueError, KeyError, TypeError, AttributeError,
               IndexError, OverflowError, RuntimeError)


def read_sources(store, batch=None, *, require_plan=False):
    """Return records, verified summary rows by path, and score-blocking errors."""
    store = Path(store).resolve() if store is not None else None
    planned = False
    deployment = None
    errors = []
    if batch:
        batch = Path(batch).resolve()
        protocol, digest = load_protocol()
        plan = batch.parent / 'batch_plans' / (batch.stem + '.json')
        try:
            rows = [loads(line) for line in batch.read_text(encoding='utf-8').splitlines()
                    if line.strip()]
            _require(rows and all(isinstance(row, dict) for row in rows), 'invalid or empty batch')
        except _BAD_SOURCE as exc:
            return [], {}, ['unreadable batch: %s' % exc]
        planned = plan.exists() or plan.is_symlink() or any(
            'batch_plan_sha256' in row or 'batch_id' in row for row in rows)
        if planned or require_plan:
            try:
                deployment = _check_plan(plan, batch, rows, protocol, digest)
            except _BAD_SOURCE as exc:
                errors.append('invalid or missing predeclared plan: %s' % exc)
        entries = [(None, row) for row in rows]
    else:
        if require_plan:
            return [], {}, ['--require-plan requires --batch']
        if not store or not store.is_dir():
            return [], {}, ['episode store is not a directory']
        entries = [(path, None) for path in sorted(store.glob('*.json'))]
    seen, profiles = set(), set()
    out, by_path = [], {}
    binding = 'PLANNED' if planned else 'UNPLANNED' if batch else 'STORE'
    for i, (path, row) in enumerate(entries, 1):
        try:
            if row is not None:
                path = _locate(batch, store, row)
                _require(path.resolve().parent == path.absolute().parent, 'unsafe episode path')
            _require(not path.is_symlink() and path.is_file(), 'missing or linked episode')
            raw = path.read_bytes()
            data = loads(raw.decode('utf-8'))
            _require(isinstance(data, dict) and 'benchmark_cell' not in data,
                     'expected episode object without a self-declared batch label')
            rec = EpisodeSource(data, hashlib.sha256(raw).hexdigest(), binding)
            if row is not None:
                spec = protocol['scenarios'][row['scenario']]
                _bind(row, rec, spec, planned, deployment)
            # Duplicate copies, aliases, or edited copies retaining a run ID
            # cannot inflate n. Model-only fixtures live in a separate cell.
            keys = [('bytes', rec.sha256)]
            for key, value in (('run_id', rec.get('run_id')),
                               ('evidence_id', rec.get('final_state', {}).get('evidence_id'))):
                if value:
                    keys.append((key, rec.get('record_kind'), value))
            if row is not None and 'run' in row:
                _require(type(row['run']) is int and row['run'] > 0, 'invalid run index')
                keys.append(('slot', row['scenario'], row['run']))
            _require(seen.isdisjoint(keys), 'duplicate bytes, run_id, evidence_id, or slot')
            seen.update(keys)
            if row is not None:
                if planned:
                    profiles.add(rec['runtime_fingerprint'])
                by_path[str(path)] = row
            out.append((str(path), rec))
        except _BAD_SOURCE as exc:
            label = 'row %d' % i if row is not None else path.name
            errors.append('%s: %s' % (label, exc))
    if len(profiles) > 1:
        errors.append('mixed runtime fingerprints within planned batch')
    return out, by_path, errors
