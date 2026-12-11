"""Keep a sensitive prompt away from a model that is not cleared for it.

The config's `sensitivity` block names ordered levels, the words that raise a prompt to a level and
which guard findings do the same; every target has a `clearance` (its highest level). A prompt goes
only to a target whose clearance reaches the prompt's level: the router's pick is rerouted to the
nearest cleared target (or blocked), and a manual choice is blocked. Off when there is no block.

Heuristic: it knows the words you list and the shapes the guard knows, nothing else.
"""

from __future__ import annotations

import re

from . import guard
from .policy import TIERS


def level(cfg: dict, prompt: str) -> int:
    """Index into `levels` of the most sensitive thing the prompt holds."""
    s, order = cfg["sensitivity"], cfg["sensitivity"]["levels"]
    found = 0
    for name, words in (s.get("words") or {}).items():
        for word in words:
            if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", prompt, re.I):
                found = max(found, order.index(name))
    from_guard = s.get("from_guard") or {}
    for category, *_ in guard.scan(prompt):
        if category in from_guard:
            found = max(found, order.index(from_guard[category]))
    return found


def clearance(cfg: dict, target: str) -> int:
    order = cfg["sensitivity"]["levels"]
    return order.index(cfg["targets"][target].get("clearance", order[0]))  # unlisted = lowest


def enforce(cfg: dict, prompt: str, target: str, allow_local: bool = True,
            reroute: bool = True) -> tuple[str, str | None]:
    """(target to use, note when it changed). Raises guard.Blocked when nothing cleared may have it."""
    if not cfg.get("sensitivity"):
        return target, None
    order, targets = cfg["sensitivity"]["levels"], cfg["targets"]
    need = level(cfg, prompt)
    if clearance(cfg, target) >= need:
        return target, None
    why = f"the prompt is {order[need]} and {target} is only cleared for {order[clearance(cfg, target)]}"
    if not reroute or cfg["sensitivity"].get("on_exceed", "reroute") == "block":
        raise guard.Blocked(f"{why}; use a cleared target, or change `sensitivity` in your targets.yaml")

    def rank(name: str) -> int:
        return TIERS.index(targets[name]["tier"])

    cleared = [n for n, t in targets.items()
               if clearance(cfg, n) >= need and (allow_local or t["vendor"] != "local")]
    if not cleared:
        raise guard.Blocked(f"{why}, and no target is cleared for {order[need]}")
    # The nearest tier, preferring the same or a stronger model over a weaker one.
    best = min(cleared, key=lambda n: (abs(rank(n) - rank(target)), rank(n) < rank(target)))
    return best, f"{order[need]} prompt: {target} is not cleared, using {best}"
