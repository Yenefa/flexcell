"""EvoBot self-evolution loop (Phase 4).

Observe -> Diagnose -> Propose -> Validate -> Execute -> Verify -> Retain/Rollback.

Owner: Lead. Depends on flexcell_safety.model (frozen) and, through duck-typed
dicts, on whatever flexcell_agent.runtime returns. It never imports flexcell_agent
at module level so it can be unit-tested and reasoned about on its own.
"""

__all__ = ['episode', 'diagnose', 'propose', 'retain', 'loop']
