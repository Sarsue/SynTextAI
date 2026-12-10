"""Operations: one of Syntext's five modules (see api/language/__init__.py).

What the running product reports about itself, without customer text.

    report_event(name, ms=None, **fields)   one structured line in the logs
    stage(name, **fields)                   time a block; reports when it ends
    safe_text(text)                         a fingerprint and a length, never
                                            the words, for anything a customer
                                            typed

The cost ledger (services/llm_service.cost_ledger), answer traces
(agents/trace.py) and benchmarks (api/evals) belong here too, and move in as
they change. Query statistics over time are the next piece.
"""
from api.core.log_safety import safe_text
from api.core.timing import emit as report_event
from api.core.timing import stage

__all__ = ["report_event", "safe_text", "stage"]
