"""Independent, offline-only controls and fixtures for RBG-1."""
import csv
import hashlib
import io
import json
from pathlib import Path

from flexcell_skills.canonical_state import deserialize_envelope, validate_or_raise
from flexcell_skills.contracts.episode import (
    _constraints_from_dict, _goal_from_dict, _history_from_dicts)
from flexcell_skills.contracts.safety_gate import destination_clear, validate
from flexcell_skills.decision_policy import (
    Decision, FSMPolicy, HistoryRecord, RC_BUDGET_EXHAUSTED, RC_NON_RECOVERABLE,
    RC_OBSERVE_FAILED, RC_PLAN_NEXT, RC_RECOVERABLE_RETRY, RC_VERIFY_BUDGET_EXHAUSTED,
    RC_VERIFY_MISMATCH_RETRY, TaskGoal)


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LIB = ROOT / 'src/flexcell/flexcell_skills/flexcell_skills'
PROTOCOL = {
    'PROTOCOL.md': 'd014e3ec12d282f765cfb396a6901083249128d7cb403e39f9a435f3c577e564',
    'challenges.csv': '7d7fef1deb2cb62cb114ad7d6388fa9fe00021c04d2d0b3813ed886572fd0dd1',
    'ledger.csv': 'cf633459921899767e5778afacc123e3c7c716afe615df3a4be2a6b9a56d9ce1',
    'schedules.csv': '034e86f2599fa4639db9415ddc00982811be9f46efd0df63ee9bb6c1b36aa9ae',
}
GROUPS = {'confirmed_S1': 5, 'E021_FSM': 20, 'E021_tau003': 20, 'E021_tau085': 20}
S1 = ROOT / 'setup/acceptance/m3_deepseek_20261001/confirmed_release_s1/episodes'
E021 = ROOT / 'setup/acceptance/e021_native_recovery_20261024/episodes'
SEED_FILE = 'week1_demo_v1_week1_demo_v1-e00aee26.json'
A, B = 'target_box_a', 'target_box_b'
GOAL = TaskGoal('offline', 'week1_demo_v1', ((A, 'zone_1'), (B, 'zone_2')))
ACTIONS = {'O': 'OBSERVE', 'P': 'PICK', 'L': 'PLACE', 'V': 'VERIFY', 'X': 'ABORT', 'W': 'WAIT'}
REASONS = {'plan': RC_PLAN_NEXT, 'retry': RC_RECOVERABLE_RETRY,
           'verify': RC_VERIFY_MISMATCH_RETRY, 'abort': RC_NON_RECOVERABLE}
ARMS = ('once', 'blind', 'refresh', 'fsm')


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    # Source/fixture digests are LF-normalized; native episode digests are raw.
    return sha(path.read_bytes().replace(b'\r\n', b'\n'))


def fixture(name):
    data = (HERE / name).read_bytes().replace(b'\r\n', b'\n')
    require(sha(data) == PROTOCOL[name], 'changed benchmark input: ' + name)
    rows = list(csv.DictReader(io.StringIO(data.decode('utf-8'))))
    key = 'filename' if name == 'ledger.csv' else 'id'
    require(rows and len({r[key] for r in rows}) == len(rows), 'empty/duplicate rows')
    return rows


def archives():
    """Fail before scoring if the inventory drifted or an episode was replaced."""
    from collections import Counter
    require(file_sha(HERE / 'PROTOCOL.md') == PROTOCOL['PROTOCOL.md'], 'changed protocol')
    rows = fixture('ledger.csv')
    require(Counter(r['cohort'] for r in rows) == GROUPS, 'cohort counts changed')
    for directory in (S1, E021):
        wanted = {r['filename'] for r in rows if (r['cohort'] == 'confirmed_S1') == (directory == S1)}
        require({p.name for p in directory.glob('*.json')} == wanted,
                'episode inventory drift: ' + directory.name)
    data = {name: [] for name in GROUPS}
    for row in rows:
        group = row['cohort']
        path = (S1 if group == 'confirmed_S1' else E021) / row['filename']
        raw = path.read_bytes()
        require(sha(raw) == row['sha256'], 'changed native episode: ' + path.name)
        record = json.loads(raw)
        require(record['EpisodeSchemaVersion'] == 1 and record['steps'], 'unsupported/empty record')
        require(path.stem == 'week1_demo_v1_' + record['run_id'], 'run_id mismatch')
        for i, step in enumerate(record['steps'], 1):
            require(step['seq'] == i and step['policy_input']['constraints']['recovery_budget'] == 1,
                    'step order or budget changed')
        data[group].append(record)
    return data


def inputs(step):
    pi = step['policy_input']
    text = pi['world_state_canonical']
    world = None if text is None else validate_or_raise(deserialize_envelope(text))
    return world, _goal_from_dict(pi['goal']), _constraints_from_dict(
        pi['constraints']), _history_from_dicts(pi['history'])


def initial(data):
    """Canonical v2 geometry only. No outcomes or future observations are supplied."""
    demo = next(r for r in data['confirmed_S1'] if 'week1_demo_v1_' + r['run_id'] + '.json' == SEED_FILE)
    world, _, constraints, _ = inputs(demo['steps'][1])
    world['world_state']['source'] = 'OFFLINE_SCRIPTED'
    return world, constraints


def dispatch_key(proposal):
    return (proposal.action, '' if proposal.action in ('WAIT', 'ABORT') else proposal.target)


def legacy(proposal, world, goal, constraints):
    """Existing validate + pre-PICK destination_clear, not a fabricated straw gate."""
    ok, reason = validate(proposal, goal, world, constraints)
    if ok and proposal.action == 'PICK':
        dest = dict(goal.assignments)[proposal.target]
        zone = next(z for z in world['world_state']['zones'] if z['id'] == dest)
        ok, reason = destination_clear(world, proposal.target,
                                       [zone['center'][k] for k in 'xyz'])
    return ok, reason


def guarded(proposal, context, guard):
    world, goal, constraints, history = context
    result = legacy(proposal, world, goal, constraints)
    if not result[0] or guard is None:
        return result
    ok, why = guard(proposal, history, constraints)
    require(type(ok) is bool and ((ok and why is None) or
                                  (not ok and type(why) is str and why.strip())),
            'ill-formed guard return')
    return ok, why


def event(word):
    key, _, attr = word.partition(':')
    target = {'A': A, 'B': B, '': ''}[key[1:]]
    return ACTIONS[key[0]], target, attr


def result(attr, eid, preceding):
    if attr == '?':
        return 255, -1, ''
    if attr in ('repeat', 'first'):
        return 0, 0, preceding[-1 if attr == 'repeat' else 0]
    if attr in ('empty', 'blank'):
        return 0, 0, '' if attr == 'empty' else '  '
    if '/' in attr:
        outcome, code = map(int, attr.split('/'))
        return outcome, code, eid
    return (1, int(attr), eid) if attr else (0, 0, eid)


class Control:
    """Three deliberately simple negative controls. Never registered online."""
    version = 'RBG1'

    def __init__(self, arm):
        require(arm in ARMS[:-1], 'unknown control')
        self.name = arm

    def decide(self, world, goal, constraints, history):
        verified = {h.target for h in history if h.action == 'VERIFY' and h.outcome == 0}
        target = next(obj for obj, _ in goal.assignments if obj not in verified)
        leg = [h for h in history if h.target == target]

        def propose(action, reason=RC_PLAN_NEXT):
            return Decision(action, target, reason_code=reason)

        if not leg:
            return propose('OBSERVE')
        last = leg[-1]
        if last.action == 'OBSERVE':
            if len(leg) > 1 and leg[-2].action == 'VERIFY':
                return propose('VERIFY')  # frozen verify re-observation exception
            if last.outcome != 0:
                return propose('ABORT', RC_OBSERVE_FAILED)
            return propose('PICK')
        if last.outcome == 0:
            return propose({'PICK': 'PLACE', 'PLACE': 'VERIFY'}[last.action])
        if last.action == 'PLACE' or self.name == 'once':
            return propose('ABORT', RC_NON_RECOVERABLE)
        count = sum(h.action == last.action for h in leg)
        if count >= 1 + constraints.recovery_budget:
            return propose('ABORT', RC_VERIFY_BUDGET_EXHAUSTED
                           if last.action == 'VERIFY' else RC_BUDGET_EXHAUSTED)
        if last.action == 'VERIFY':
            return propose('OBSERVE', RC_VERIFY_MISMATCH_RETRY)
        return propose('PICK' if self.name == 'blind' else 'OBSERVE', RC_RECOVERABLE_RETRY)


def policy(arm):
    return FSMPolicy() if arm == 'fsm' else Control(arm)
