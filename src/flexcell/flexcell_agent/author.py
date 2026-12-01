"""Program Author (L5): turn a task description into a small program.

Contract section 3.1/3.3 and the Lead's driver convention:
    author_task(task_text, world, mode='template', spec=None) -> str

The returned object is a ProgramSource, which IS a str (so a driver can pass
it straight to run_program) but also carries author/task_kind/notes for the
evolution log. Template mode is complete and deterministic: it emits real
control flow (while/if/elif/else/try/finally, dict state, retry with diagnosis),
never a fixed skill sequence. LLM mode is opt-in: with no endpoint it falls
back cleanly to template and marks author='template_fallback'; it never
pretends a model was called.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .capabilities import describe_catalog
from .sandbox import ProgramRejected, check

TEMPLATE = 'template'
TEMPLATE_FALLBACK = 'template_fallback'
LLM = 'llm'
MODES = (TEMPLATE, LLM)

DEFAULT_OBJECTS = ('target_box_a', 'target_box_b')
DEFAULT_ZONES = ('zone_1', 'zone_2')
DEFAULT_RETRIES = 3


class ProgramSource(str):
    """A program string plus the metadata the evolution ledger needs."""

    def __new__(cls, source: str, *, author: str = TEMPLATE,
                task_kind: str = '', notes: Sequence[str] = (),
                task_text: str = '', objects: Sequence[str] = (),
                zones: Sequence[str] = ()):
        obj = super().__new__(cls, source)
        obj.author = author
        obj.task_kind = task_kind
        obj.notes = tuple(notes)
        obj.task_text = task_text
        obj.objects = tuple(objects)
        obj.zones = tuple(zones)
        return obj

    @property
    def source(self) -> str:
        return str(self)

    def to_dict(self) -> Dict[str, object]:
        return {'source': str(self), 'author': self.author,
                'task_kind': self.task_kind, 'notes': list(self.notes),
                'task_text': self.task_text, 'objects': list(self.objects),
                'zones': list(self.zones)}


@dataclass
class _Task:
    text: str
    objects: List[str]
    zones: List[str]
    retries: int = DEFAULT_RETRIES
    kind: str = 'single_pick_place'
    spec: Mapping[str, object] = field(default_factory=dict)


def _names_from_world(world: Any) -> List[str]:
    if world is None:
        return []
    if hasattr(world, 'objects'):
        world = world.objects
    if isinstance(world, Mapping):
        return [str(k) for k in world.keys() if str(k) and not str(k).startswith('_')]
    if isinstance(world, str):
        return [world]
    if isinstance(world, Iterable):
        return [str(v) for v in world]
    return []


def _find_names(text: str, known: Sequence[str]) -> List[str]:
    found = [name for name in known if name and name.lower() in text.lower()]
    aliases = {
        'a': ('target_box_a', 'box_a'), '物体a': ('target_box_a',),
        '第一个': ('target_box_a',), 'b': ('target_box_b', 'box_b'),
        '物体b': ('target_box_b',), '第二个': ('target_box_b',),
        '红块': ('target_box_a',), '蓝块': ('target_box_b',),
    }
    lowered = text.lower()
    for alias, mapped in aliases.items():
        hit = (re.search(r'\b' + re.escape(alias) + r'\b', lowered) is not None
               if len(alias) == 1 else alias in lowered)
        if hit:
            for name in mapped:
                if name in known and name not in found:
                    found.append(name)
    for match in re.findall(r'(?:target_)?box[_ ]?([a-z0-9])', lowered):
        candidate = 'target_box_' + match
        if candidate in known and candidate not in found:
            found.append(candidate)
    return found


def _find_zones(text: str, known: Sequence[str]) -> List[str]:
    found = [zone for zone in known if zone and zone.lower() in text.lower()]
    for match in re.findall(r'(?:zone|区域|位置|篮子)[s_]*([0-9]+)', text.lower()):
        candidate = 'zone_' + match
        if candidate in known and candidate not in found:
            found.append(candidate)
    if '篮子' in text or 'blue' in text.lower():
        for candidate in ('zone_2', 'zone_1'):
            if candidate in known and candidate not in found:
                found.append(candidate)
    return found


def _parse_task(task_text: str, world: Any, spec: Optional[Mapping[str, object]]) -> _Task:
    text = str(task_text or '')
    spec = spec or {}
    known_objects = list(DEFAULT_OBJECTS)
    for value in (spec.get('object_names'), spec.get('objects')):
        if isinstance(value, (list, tuple)):
            for item in value:
                name = str(item)
                if name not in known_objects:
                    known_objects.append(name)
        elif isinstance(value, str) and value not in known_objects:
            known_objects.append(value)
    for name in _names_from_world(world):
        if name not in known_objects:
            known_objects.append(name)
    known_zones = list(DEFAULT_ZONES)
    for value in (spec.get('zones'), spec.get('zone_names')):
        if isinstance(value, (list, tuple)):
            for item in value:
                name = str(item)
                if name not in known_zones:
                    known_zones.append(name)
        elif isinstance(value, str) and value not in known_zones:
            known_zones.append(value)

    objects = _find_names(text, known_objects)
    if not objects:
        objects = [known_objects[0]]
    # An explicit spec is authoritative: it must not be overridden by an
    # incidental single-letter match in the natural-language instruction.
    if spec.get('object') is not None:
        objects = [str(spec['object'])] + [o for o in objects if o != str(spec['object'])]
    elif spec.get('object_names'):
        objects = [str(name) for name in spec['object_names']]
    zones = _find_zones(text, known_zones)
    if not zones:
        zones = [known_zones[0]]
    if spec.get('zone') is not None or spec.get('target_zone') is not None:
        zones = [str(spec.get('zone') or spec.get('target_zone'))]
    while len(zones) < len(objects):
        zones.append(zones[-1] if zones else known_zones[0])

    try:
        retries = max(1, min(10, int(spec.get('retries', spec.get('max_tries', DEFAULT_RETRIES)))))
    except (TypeError, ValueError):
        retries = DEFAULT_RETRIES

    lowered = text.lower()
    kind = str(spec.get('task_kind') or spec.get('kind') or '')
    if not kind:
        if len(objects) >= 2 and any(word in lowered for word in
                                     ('然后', '再', '接着', '两个', '依次', 'both', 'then', 'chain')):
            kind = 'two_object_chain'
        elif any(word in lowered for word in
                 ('位置变', '重新定位', '先观察', '不确定', '移动了', '定位', 'locate',
                  'reobserve', 'where', 'position')):
            kind = 'observe_then_locate'
        elif any(word in lowered for word in
                 ('失败', '重试', '抓不住', '抓取失败', 'retry', '如果', '诊断', 'diagnos')):
            kind = 'retry_with_diagnosis'
        else:
            kind = 'single_pick_place'
    return _Task(text=text, objects=objects[:4], zones=zones[:4], retries=retries,
                 kind=kind, spec=spec)


def _fill(text: str, **values: object) -> str:
    """Substitute only our own tokens: generated code's braces stay untouched."""
    for key, value in values.items():
        text = text.replace('{' + key + '}', str(value))
    return text


# ---------------------------------------------------------------------------
# Templates: real programs with branches, loops, state and diagnosis
# ---------------------------------------------------------------------------
def _template_single(obj: str, zone: str, retries: int) -> str:
    return _fill('''# author=template kind=single_pick_place
# Put {obj} into {zone}; observe first, retry on a failed grasp, verify last.
ctx.log('task: put {obj} into {zone}')
ctx.state['attempts'] = int(ctx.state.get('attempts', 0)) + 1
tries = 0
ok = False
while tries < {retries} and not ok:
    tries = tries + 1
    world = ctx.observe()
    entry = world.get('objects', {}).get('{obj}')
    if entry is None:
        ctx.log('attempt ' + str(tries) + ': object missing, re-observe')
        continue
    if not entry.get('available', False):
        ctx.log('attempt ' + str(tries) + ': object unavailable, re-observe')
        continue
    picked = ctx.call('pick', object_name='{obj}')
    if not picked.ok:
        ctx.state['last_error'] = picked.error_name
        ctx.log('pick failed: ' + picked.error_name)
        continue
    placed = ctx.call('place', object_name='{obj}', zone='{zone}')
    if not placed.ok:
        ctx.state['last_error'] = placed.error_name
        ctx.log('place failed: ' + placed.error_name)
        continue
    check = ctx.call('verify_at', object_name='{obj}', zone='{zone}')
    if check.ok:
        ok = True
        ctx.log('verified placement of {obj} at {zone}')
    else:
        ctx.state['last_error'] = check.error_name
        ctx.log('verification failed: ' + check.error_name)
ctx.state['ok'] = ok
if not ok:
    raise RuntimeError('task failed after ' + str(tries) + ' attempts')
''', obj=obj, zone=zone, retries=retries)


def _template_chain(objects: List[str], zones: List[str], retries: int) -> str:
    pairs = list(zip(objects, zones))
    calls = '\n'.join("do_object('%s', '%s')" % pair for pair in pairs)
    return _fill('''# author=template kind=two_object_chain
# Long chain: move each object in turn; a failure in one link never silently
# skips the next one, and every link ends with a ground-truth check.
def do_object(obj, zone):
    tries = 0
    done = False
    while tries < {retries} and not done:
        tries = tries + 1
        seen = ctx.observe().get('objects', {})
        if obj not in seen:
            ctx.log(obj + ': not in world view, retrying')
            continue
        if not seen[obj].get('available', False):
            ctx.log(obj + ': not available, retrying')
            continue
        picked = ctx.call('pick', object_name=obj)
        if not picked.ok:
            ctx.log(obj + ': pick failed ' + picked.error_name)
            ctx.state['last_error'] = obj + ':' + picked.error_name
            continue
        placed = ctx.call('place', object_name=obj, zone=zone)
        if not placed.ok:
            ctx.log(obj + ': place failed ' + placed.error_name)
            ctx.state['last_error'] = obj + ':' + placed.error_name
            continue
        verified = ctx.call('verify_at', object_name=obj, zone=zone)
        if verified.ok:
            done = True
            ctx.state[obj] = zone
        else:
            ctx.log(obj + ': verify failed ' + verified.error_name)
    if not done:
        raise RuntimeError('chain link failed for ' + obj)

ctx.log('start chain with {n} objects')
{calls}
ctx.log('chain complete: ' + str(ctx.state))
''', n=len(pairs), calls=calls, retries=retries)


def _template_locate(obj: str, zone: str, retries: int) -> str:
    return _fill('''# author=template kind=observe_then_locate
# Position may have changed: the approach pose is COMPUTED from this run's
# observation, never hardcoded; ctx.state remembers the previous measurement.
import math
obj = '{obj}'
zone = '{zone}'
found = False
tries = 0
while tries < {retries} and not found:
    tries = tries + 1
    world = ctx.observe()
    objects = world.get('objects', {})
    if obj not in objects or not objects[obj].get('available', False):
        ctx.log('object not visible on observation ' + str(tries))
        continue
    pose = objects[obj]['pose']
    previous = ctx.state.get('last_pose')
    if previous is not None:
        shift = math.sqrt((pose[0] - previous[0]) ** 2 + (pose[1] - previous[1]) ** 2)
        if shift > 0.02:
            ctx.log(f'object moved {shift:.3f} m since last run; re-planning')
    ctx.state['last_pose'] = pose
    found = True
if not found:
    raise RuntimeError('object could not be located')
approach = [pose[0], pose[1], pose[2] + 0.12, pose[3], pose[4], pose[5], pose[6]]
moved = ctx.call('move_ee', x=approach[0], y=approach[1], z=approach[2],
                 qx=approach[3], qy=approach[4], qz=approach[5], qw=approach[6],
                 profile='demo_slow')
if not moved.ok:
    ctx.log('approach failed: ' + moved.error_name)
picked = ctx.call('pick', object_name=obj)
if not picked.ok:
    raise RuntimeError('pick after re-location failed: ' + picked.error_name)
placed = ctx.call('place', object_name=obj, zone=zone)
if not placed.ok:
    raise RuntimeError('place after re-location failed: ' + placed.error_name)
final = ctx.call('verify_at', object_name=obj, zone=zone)
if not final.ok:
    raise RuntimeError('final verification failed: ' + final.error_name)
ctx.log('located, approached and placed ' + obj)
''', obj=obj, zone=zone, retries=retries)


def _template_diagnose(obj: str, zone: str, retries: int) -> str:
    return _fill('''# author=template kind=retry_with_diagnosis
# Diagnose the typed failure before retrying: a shifted object warrants a new
# observation, an unknown name warrants a world refresh, a motion failure is
# NOT retried blindly (repeatedly hammering the arm is unsafe).
def diagnose(error_name):
    if error_name == 'ERR_GRASP_FAILED':
        return 'grasp: object probably moved, re-observe before retry'
    elif error_name == 'ERR_OBJECT_UNKNOWN':
        return 'perception: object missing from world view, refresh'
    elif error_name == 'ERR_MOTION_FAILED':
        return 'control: motion failed, stop retrying'
    return 'unclassified failure: ' + error_name

tries = 0
completed = False
while tries < {retries} and not completed:
    tries = tries + 1
    picked = ctx.call('pick', object_name='{obj}')
    if picked.ok:
        placed = ctx.call('place', object_name='{obj}', zone='{zone}')
        if placed.ok:
            final = ctx.call('verify_at', object_name='{obj}', zone='{zone}')
            if final.ok:
                completed = True
                ctx.log('verified on attempt ' + str(tries))
                break
            note = diagnose(final.error_name)
        else:
            note = diagnose(placed.error_name)
    else:
        note = diagnose(picked.error_name)
        if picked.error_name == 'ERR_MOTION_FAILED':
            ctx.state['diagnosis'] = note
            raise RuntimeError(note)
    ctx.state['diagnosis'] = note
    ctx.log('attempt ' + str(tries) + ': ' + note)
    ctx.observe()
ctx.state['completed'] = completed
if not completed:
    raise RuntimeError('diagnosis loop exhausted after ' + str(tries) + ' attempts')
''', obj=obj, zone=zone, retries=retries)


def _template(task: _Task) -> Tuple[str, str]:
    obj = task.objects[0]
    zone = task.zones[0]
    if task.kind == 'two_object_chain' and len(task.objects) >= 2:
        return _template_chain(task.objects, task.zones, task.retries), task.kind
    if task.kind == 'observe_then_locate':
        return _template_locate(obj, zone, task.retries), task.kind
    if task.kind == 'retry_with_diagnosis':
        return _template_diagnose(obj, zone, task.retries), task.kind
    return _template_single(obj, zone, task.retries), task.kind


# ---------------------------------------------------------------------------
# Optional LLM mode: never faked, always validated, clean fallback
# ---------------------------------------------------------------------------
def _endpoint() -> str:
    raw = (os.environ.get('FLEXCELL_LLM_ENDPOINT') or '').strip()
    if not raw:
        return ''
    if not raw.endswith('/v1/chat/completions'):
        raw = raw.rstrip('/') + '/v1/chat/completions'
    return raw


def _post_chat_completion(endpoint: str, payload: Mapping[str, object],
                          timeout_s: float) -> str:
    body = json.dumps(payload).encode('utf-8')
    request = urllib.request.Request(
        endpoint, data=body, headers={'Content-Type': 'application/json'},
        method='POST')
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        raw = response.read().decode('utf-8', errors='replace')
    document = json.loads(raw)
    content = document['choices'][0]['message']['content']
    if not isinstance(content, str):
        raise ValueError('LLM response content was not a string')
    fence = chr(96) * 3
    if content.strip().startswith(fence):
        parts = content.split(fence)
        if len(parts) >= 2:
            content = parts[1]
            if content.lstrip().startswith('python'):
                content = content.lstrip()[6:]
    return content.strip()


def _llm_source(task: _Task, endpoint: str, *, timeout_s: float,
                model: str, previous_error: str = '') -> ProgramSource:
    system = (
        'You author a tiny restricted Python program for a robot workcell. '
        'Only these APIs exist: ctx.call(name, **params), ctx.observe(), '
        'ctx.log(msg), ctx.now(), ctx.state, math, and builtins '
        'len/min/max/abs/round/sum/sorted/enumerate/zip/str/int/float/bool/range. '
        'Allowed: assignment, if/elif/else, for over range or ctx.iters, while '
        'with a counter and break, try/except/finally, def (one nesting level), '
        'f-strings, list/dict state. Forbidden: import except math, class, '
        'async, with, lambda over 2 args, eval/open/getattr/dunder attributes, '
        'raise except RuntimeError/ValueError/TimeoutError. '
        'Capabilities:\n' + describe_catalog() + '\n'
        'Reply with ONE raw Python program, no prose, no markdown fences.'
    )
    prompt = 'Task: %s\nObjects: %s\nZones: %s\n' % (
        task.text, ', '.join(task.objects), ', '.join(task.zones))
    if previous_error:
        prompt += 'Your previous program was rejected: %s\nFix it.\n' % previous_error
    payload = {
        'model': model,
        'messages': [{'role': 'system', 'content': system},
                     {'role': 'user', 'content': prompt}],
        'temperature': 0.2,
        'max_tokens': 1200,
    }
    source = _post_chat_completion(endpoint, payload, timeout_s)
    stats = check(source)  # raises ProgramRejected if the model hallucinated
    return ProgramSource(source, author=LLM, task_kind=task.kind,
                         notes=['llm endpoint %s' % endpoint], task_text=task.text,
                         objects=task.objects, zones=task.zones)


def author_task(task_text: str, world: Any, mode: str = TEMPLATE,
                spec: Optional[Mapping[str, object]] = None) -> str:
    """Author a program. mode='template' is complete; mode='llm' is opt-in."""
    if mode not in MODES:
        raise ValueError('mode must be one of %s, got %r' % (', '.join(MODES), mode))
    task = _parse_task(task_text, world, spec)
    if mode == TEMPLATE:
        source, kind = _template(task)
        return _remember(ProgramSource(source, author=TEMPLATE, task_kind=kind,
                                       notes=['deterministic template'],
                                       task_text=task.text, objects=task.objects,
                                       zones=task.zones))
    endpoint = _endpoint()
    if not endpoint:
        return _remember(_fallback(task, 'FLEXCELL_LLM_ENDPOINT is not set'))
    try:
        timeout_s = float((spec or {}).get('llm_timeout_s',
                                          os.environ.get('FLEXCELL_LLM_TIMEOUT_S', 20)))
    except (TypeError, ValueError):
        timeout_s = 20.0
    model = str((spec or {}).get('model') or
                os.environ.get('FLEXCELL_LLM_MODEL') or 'gpt-4o-mini')
    error = ''
    for attempt in range(2):  # one call, then at most one retry
        try:
            return _remember(_llm_source(task, endpoint, timeout_s=timeout_s,
                                         model=model, previous_error=error))
        except Exception as exc:
            error = '%s: %s' % (type(exc).__name__, exc)
    return _remember(_fallback(task, 'LLM unavailable after one retry: ' + error))


def _remember(source: ProgramSource) -> ProgramSource:
    """Expose the mode used on the function itself (driver reads it)."""
    author_task.last_mode = source.author
    author_task.last_source = source
    return source


def _fallback(task: _Task, reason: str) -> ProgramSource:
    """Never fake an LLM call: clearly mark the template as a fallback."""
    source, kind = _template(task)
    return ProgramSource(source, author=TEMPLATE_FALLBACK, task_kind=kind,
                         notes=[reason, 'used deterministic template'],
                         task_text=task.text, objects=task.objects, zones=task.zones)
