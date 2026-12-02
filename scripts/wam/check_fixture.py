#!/usr/bin/env python3
"""Print the pinned shadow fixture hash and its provenance (no inference)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src' / 'flexcell'))

from flexcell_wam.fixture import SHADOW_FIXTURE, fixture_sha256


def main() -> int:
    print(json.dumps({
        'no_real_inference': True,
        'fixture_sha256': fixture_sha256(),
        'name': SHADOW_FIXTURE['name'],
        'provenance': SHADOW_FIXTURE['provenance'],
        'horizon': len(SHADOW_FIXTURE['actions']),
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
