"""Deliver what was asked for: make it, check it, and make it again saying what was wrong.

An AI does not always do what it was told, so a tool that passes on whatever comes back is
only as good as its luck. until_right is the one loop for that, whatever is being made: a
script, a picture, a clip, an answer in a form. What counts as wrong is the tool's to say,
in code where code can tell and by asking a model where it cannot.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, List, Optional, Sequence

from api.addon.jobs import Stopped


@dataclass
class Checked:
    """The best of what was made. `wrong` is empty when it is right, and otherwise has to be
    shown to a person: it is never passed on in silence."""
    made: Any
    wrong: List[Any] = field(default_factory=list)
    tries: int = 1
    ended_by: Optional[Exception] = None      # why it was not tried again, when something stopped that


async def until_right(make: Callable[[Sequence[Any]], Awaitable[Any]], check: Callable[[Any], Awaitable[Sequence[Any]]],
                      again: int = 2) -> Checked:
    """`make(wrong)` makes one, told what was wrong with the last; `check(made)` says what is wrong with it.

    Tried again up to `again` times. The one with the fewest faults is given back, the first of
    them when two are as good. An error in the first try is the caller's. In a later one it ends
    the trying and the best so far is kept, because it may have been paid for.
    """
    best: Optional[Checked] = None
    wrong: List[Any] = []
    for number in range(1, again + 2):
        try:
            made = await make(wrong)
            wrong = list(await check(made))
        except (Stopped, asyncio.CancelledError):
            raise
        except Exception as error:
            if best is None:
                raise
            best.ended_by = error
            return best
        if best is None or len(wrong) < len(best.wrong):
            best = Checked(made, wrong)
        best.tries = number
        if not wrong:
            break
    return best
