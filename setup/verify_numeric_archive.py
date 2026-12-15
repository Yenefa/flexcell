#!/usr/bin/env python3
"""Check compatibility of the consumer's VERIFY geometry on eight frozen logs.

No Gazebo, no ROS. A log adapter supplies the original numeric fields as a
duck-typed result. Old textual outcomes, original failures, and duplicates are
accounted for explicitly. We never turn a log lacking XYZ into a success.
"""
import hashlib
import math
from pathlib import Path
import sys
from types import SimpleNamespace as NS

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'src/flexcell/flexcell_skills'))

from flexcell_skills.contracts.receipt_json import loads, same_typed  # noqa: E402
from flexcell_skills.skill_contract import check_verify  # noqa: E402

FILES = {
    'carry_velocity_20261001/correlated_logs/verify.jsonl':
        'b8b75e67a448a0fb8f033b89d94a5e1c03238305cdb1f86c611501cc6c3f68e7',
    'carry_velocity_20261001/initial_logs/verify.jsonl':
        'cfb2ee7e2dd551fdae647558594999f736f5514c08550326bea928629b4ae683',
    'hardening_20261002/structured_logs/verify.jsonl':
        '2ba68145b7a22adc2df7158be590ab99d92ed6c601acc74493b42e99a9bb6c85',
    'issue121_closure_20261106/orig-point-regrasp/verify.jsonl':
        '9b1b29c4474ed6d31934debcf5f03c730c3822dfb806f5a1b0cc502fd40caf74',
    'm3_deepseek_20261001/accepted_goal_s3_s4/verify_matched.jsonl':
        'de27f899d9bef66de7d371b5c248b56f4bd98062223d7252310579c8a2cc264e',
    'week1/verify.jsonl': 'f85a2aa09af01f2a8bbdfe9403659c7dccd7766228621f75848d561cc6d1b20e',
    'week15/cs_20260926/verify.jsonl': '1085abfa8e2e1b091f1f2cf0b90d9afe292afdf199f8d147a37312b64f73399e',
    'week15/verify.jsonl': 'a3c4902cb1803847c1bd618d2d2dfedf13666b329065ec3bca0f356c56c4c395',
}


def require(ok, problem):
    if not ok:
        raise ValueError(problem)


def verify():
    records, total = {}, 0
    for path, expected in FILES.items():
        raw = (HERE / 'acceptance' / path).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == expected, 'archive drift: ' + path)
        for line in raw.splitlines():
            row = loads(line)
            total += 1
            key = row['evidence_id']
            require(key and same_typed(records.setdefault(key, row), row),
                    'conflicting evidence ID: ' + str(key))
    passed, mismatch, rejected = 0, 0, 0
    for key, r in records.items():
        success = {'0': True, 'VERIFIED': True, 'MISMATCH': False}[r['outcome']]
        require(success is r['verified'], 'verdict contradiction: ' + key)
        x, y, z = r['measured']
        require((math.dist((x, y, z), r['expected']) <= r['tolerance_m']) == success,
                'XYZ contradiction: ' + key)
        # Original files store arrays; only the adapter creates message fields.
        reply = NS(outcome=0, has_measured_pose=True, verified=True,
                   measured_pose=NS(position=NS(x=x, y=y, z=z)),
                   position_error_m=r['position_error_m'])
        for field in ('error_code', 'status'):
            if field in r:
                setattr(reply, field, r[field])

        def check():
            return check_verify(reply, expected_position=r['expected'], tolerance_m=r['tolerance_m'])

        if not success:
            # Old textual MISMATCH logs have no wire status/error_code. The
            # adapter supplies ERR_NONE for a measured verdict, not a claim
            # about metadata absent from the underlying file.
            reply.outcome, reply.verified = 1, False
            reply.error_code = r.get('error_code', 0)
            require(check() is None, 'genuine mismatch rejected: ' + key)
            reply.outcome, reply.verified = 0, True
            # Negative control: forge "verified" with a zero error. The real
            # out-of-bounds coordinates must still defeat that contradiction.
            reply.position_error_m = 0.
            require(check() is not None, 'mismatch passed as success: ' + key)
            mismatch += 1
            continue
        require(check() is None, 'valid sample rejected: ' + key)
        passed += 1
        for invalid in (math.nan, -math.inf, math.inf, -.001):
            reply.position_error_m = invalid
            require(check() is not None, 'invalid scalar accepted: ' + key)
            rejected += 1
        reply.position_error_m = r['position_error_m']
        reply.measured_pose.position.z = math.nan
        require(check() is not None, 'invalid coordinate accepted: ' + key)
        rejected += 1
    require((total, len(records), passed, mismatch, rejected) == (108, 56, 54, 2, 270),
            'unexpected corpus coverage')
    print('VERIFY logs: %d rows, %d unique, %d duplicates' %
          (total, len(records), total - len(records)))
    print('Geometry accepted: %d/%d original positives; forged successes rejected: %d/%d' %
          (passed, passed, mismatch, mismatch))
    print('Genuine MISMATCH geometry accepted: %d/%d (adapter supplies ERR_NONE)' %
          (mismatch, mismatch))
    print('Deliberate numeric corruptions rejected: %d/%d (not independent field trials)' %
          (rejected, rejected))


if __name__ == '__main__':
    verify()
