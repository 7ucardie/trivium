"""Turn router answers into a target. Pure functions: no model, no I/O."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

# Order used when `--via` has no same-tier target at the requested vendor.
TIERS = ["local", "fast", "mid", "frontier", "max"]


@dataclass
class Decision:
    target: str
    reason: str
    answers: dict = field(default_factory=dict)  # qid -> {"choice", "p", "probabilities"}
    unsure: list = field(default_factory=list)
    scores: dict = field(default_factory=dict)  # the router's raw scores, before any correction
    private: float | None = None  # how private the model finds the prompt, when guard.judged is on


def temper(probs: dict, temperature: float) -> dict:
    """Rescale a distribution as p ** (1 / T), renormalised. T > 1 softens, T < 1 sharpens."""
    if temperature == 1.0:
        return dict(probs)
    powered = {o: max(p, 1e-12) ** (1.0 / temperature) for o, p in probs.items()}
    total = sum(powered.values())
    return {o: v / total for o, v in powered.items()}


def weigh(probs: dict, weights: dict) -> dict:
    """Multiply options by prior weights and renormalise; a correction for an option the router
    systematically under-picks. Missing options keep weight 1."""
    if not weights:
        return dict(probs)
    scaled = {o: p * weights.get(o, 1.0) for o, p in probs.items()}
    total = sum(scaled.values()) or 1.0
    return {o: v / total for o, v in scaled.items()}


def summarize(results: dict, temperatures: dict | None = None, weights: dict | None = None) -> dict:
    """{qid: {option: p}} -> {qid: {"choice", "p", "probabilities"}}, after optional option weights
    (applied to the raw scores) and calibration."""
    temperatures, weights = temperatures or {}, weights or {}
    out = {}
    for qid, raw in results.items():
        probs = temper(weigh(raw, weights.get(qid, {})), temperatures.get(qid, 1.0))
        choice = max(probs, key=probs.get)
        out[qid] = {"choice": choice, "p": probs[choice], "probabilities": probs}
    return out


def _matches(when: dict, answers: dict) -> bool:
    for qid, want in when.items():
        allowed = want if isinstance(want, list) else [want]
        if answers[qid]["choice"] not in allowed:
            return False
    return True


def decide(cfg: dict, answers: dict) -> Decision:
    floors = cfg.get("min_confidence", {})
    unsure = [q for q, a in answers.items() if a["p"] < floors.get(q, 0.0)]
    if unsure:
        detail = ", ".join(f"{q}={answers[q]['choice']}@{answers[q]['p']:.2f}" for q in unsure)
        return Decision(cfg["fallback"], f"unsure ({detail})", answers, unsure)
    for i, rule in enumerate(cfg["rules"]):
        if _matches(rule["when"], answers):
            return Decision(rule["to"], f"rule {i + 1}: {rule['when']}", answers)
    return Decision(cfg["default"], "no rule matched", answers)


def keep_local(decision: Decision, target: str, found: str, reads_files: bool = False) -> None:
    """Replace the router's choice by the local target, in place, because the guard found something."""
    decision.target = target
    decision.reason = f"kept local: {found}"
    if not reads_files and decision.answers.get("tools", {}).get("choice") == "workspace":
        decision.reason += "; the local model cannot read your files"


def alternatives(cfg: dict, answers: dict, top: int = 2) -> list[tuple[str, float]]:
    """Probability of each target, treating the questions as independent.

    Enumerates the `top` most likely options per question, routes every combination through
    the rules (thresholds ignored), and sums the joint probability per target, most likely first.
    """
    if not answers:  # the router failed
        return [(cfg["fallback"], 1.0)]
    per_question = []
    for qid, a in answers.items():
        ranked = sorted(a["probabilities"].items(), key=lambda kv: -kv[1])[:top]
        per_question.append([(qid, option, p) for option, p in ranked])
    totals: dict[str, float] = {}
    for combo in itertools.product(*per_question):
        joint = {qid: {"choice": option, "p": 1.0} for qid, option, _ in combo}
        weight = 1.0
        for _, _, p in combo:
            weight *= p
        target = decide({**cfg, "min_confidence": {}}, joint).target
        totals[target] = totals.get(target, 0.0) + weight
    return sorted(totals.items(), key=lambda kv: -kv[1])


def via(cfg: dict, target: str, vendor: str) -> str:
    """Swap target for the closest-tier target at `vendor` (local never counts as a match, and
    neither does a server with a base_url: `--via claude` means Anthropic)."""
    targets = cfg["targets"]
    if targets[target]["vendor"] == vendor and "base_url" not in targets[target]:
        return target
    tier = targets[target]["tier"]
    tier = "fast" if tier == "local" else tier
    rank = TIERS.index(tier)
    candidates = [(n, t) for n, t in targets.items() if t["vendor"] == vendor and "base_url" not in t]
    if not candidates:
        raise ValueError(f"no targets for vendor {vendor!r}")
    # Prefer the exact tier, then the nearest tier above (never quietly downgrade), then below.
    def distance(item):
        r = TIERS.index(item[1]["tier"])
        return (abs(r - rank), r < rank)
    return min(candidates, key=distance)[0]


def resolve_to(cfg: dict, name: str) -> str:
    """`--to` accepts a target name, a vendor, or a model id."""
    targets = cfg["targets"]
    if name in targets:
        return name
    for n, t in targets.items():
        if t["model"] == name:
            return n
    short = {n.split("-", 1)[1]: n for n in targets if "-" in n}
    if name in short:
        return short[name]
    raise ValueError(f"unknown target {name!r}; try one of: {', '.join(targets)}")
