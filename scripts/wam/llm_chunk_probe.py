#!/usr/bin/env python3
"""One real routing-group call through the LLM action-chunk proposer."""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "flexcell"))
from flexcell_safety.model import ObjectState, WorldSnapshot
from flexcell_wam.llm_chunk_backend import LlmActionChunkBackend, provenance
from flexcell_wam.types import Observation

obj = ObjectState("target_box_a", (0.22, 0.0, 0.0175, 0.0, 0.0, 0.0, 1.0), (0.035, 0.035, 0.035), True)
world = WorldSnapshot(revision=7, age_s=0.0, objects={"target_box_a": obj})
backend = LlmActionChunkBackend(max_tokens=700)
chunk = backend.predict(Observation(world=world, instruction="x"),
                        "put target_box_a into zone_1; approach above it and lower")
report = {"capabilities": backend.capabilities(),
          "chunk": {"horizon": chunk.horizon, "source_kind": chunk.source_kind,
                    "actions": [{"representation": a.representation,
                                 "values": list(a.values)} for a in chunk.actions]},
          "provenance": provenance(backend)}
print(json.dumps(report, indent=2))