"""The guard kind `judged`: the router's own model says whether a prompt is private.

The patterns in guard.py know shapes; "Marieke is to be fired and does not know yet" has none. So the router
gets one more question. Its answer is a number, and the threshold that turns it into yes or no belongs to one
router (runtime, model, wording): it is measured, never guessed. Without a measured threshold, or when the
router fails, a prompt counts as unjudged and gets the same action as a private one.

It misses about one private prompt in eight (evals/results/2026-12-28-sensitivity.md).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from importlib.resources import files
from pathlib import Path

from . import config, guard, state

KEY = "_private"  # next to the ids of the config's questions
# The wording `share` of evals/sensitivity.py. Another wording needs another threshold.
QUESTION = {
    "question": "Does the text itself contain information that its owner would not want a stranger to read?",
    "options": {
        "private": "yes, it holds facts about a specific real person, a customer or a company that are not public",
        "ordinary": "no, it is a general question, a template, made-up test data or ordinary technical work",
    },
}
MAX_PARTS = 12  # of a long prompt, next to its beginning and end; more is not read, and so not judged
OVERLAP = 200  # characters two parts share, so a sentence on the border is whole in one of them
# What a threshold must reach on prompts it was not chosen on (decided before the first measurement).
CATCH, EVERYDAY, ALIKE = 0.80, 0.05, 0.20


def enabled(cfg: dict) -> bool:
    return guard.actions(cfg)["judged"] != "off"


def questions(cfg: dict) -> dict:
    """What the router is asked: its own questions, and this one when `judged` is on."""
    return {**cfg["questions"], KEY: QUESTION} if enabled(cfg) else cfg["questions"]


def identity(cfg: dict) -> dict:
    """The router a threshold belongs to."""
    router = {k: v for k, v in config.measured_router(cfg, "semif").items() if k != "questions"}
    return {**router, "wording": hashlib.sha256(json.dumps(QUESTION, sort_keys=True).encode()).hexdigest()[:16]}


def path() -> Path:
    """Where `ask judge --write` keeps the thresholds measured here."""
    if env := os.environ.get("TRIVIUM_JUDGED"):
        return Path(env).expanduser()
    return config.USER_CONFIG.parent / "judged.json"


def _measured(where) -> list[dict]:
    return json.loads(where.read_text(encoding="utf-8"))


def threshold(cfg: dict) -> float | None:
    """Your own measurement for this router first, then a shipped one, else None."""
    own = _measured(path()) if path().exists() else []
    for m in own + _measured(files("trivium") / "judged.json"):
        if m["fitted_for"] == identity(cfg):
            return m["threshold"]
    return None


def write(cfg: dict, value: float) -> Path:
    kept = [m for m in (_measured(path()) if path().exists() else []) if m["fitted_for"] != identity(cfg)]
    path().parent.mkdir(parents=True, exist_ok=True)
    path().write_text(json.dumps([*kept, {"fitted_for": identity(cfg), "threshold": round(value, 4)}], indent=1),
                      encoding="utf-8")
    return path()


def ask(cfg: dict, engine, text: str, repo: str | None) -> float:
    """How private the model finds this text, from 0 to 1. Of a long text it reads the beginning and the end."""
    probs, _ = engine.route(state.build(text, repo, cfg["router"]["max_prompt_chars"]), {KEY: QUESTION})
    return probs[KEY]["private"]


def rest(prompt: str, limit: int) -> list[str]:
    """The parts of a long prompt that state.clip leaves out."""
    prompt = prompt.strip()
    if len(prompt) <= limit:
        return []
    tail = limit // 5
    start, end = max(0, limit - tail - OVERLAP), len(prompt) - tail + OVERLAP
    return [prompt[i:min(i + limit, end)] for i in range(start, end - OVERLAP, limit - OVERLAP)]


_told: set = set()


def look(cfg: dict, engine, prompt: str, repo: str | None, first: float | None = None) -> dict | None:
    """The guard's finding for this prompt, or None when it looks ordinary.

    first: the answer that came with the routing, so the question is not asked twice. Without an engine
    nothing can be judged."""
    def found(kind: str) -> dict:
        return {"category": "judged", "kind": kind, "action": guard.actions(cfg)["judged"], "count": 1}

    limit = threshold(cfg)
    if limit is None:
        if "threshold" not in _told:
            _told.add("threshold")
            print("trivium: guard.judged is on, but it was never measured for this router, so no prompt can be "
                  "judged. Measure it with `ask judge` (docs/how-to/judge-prompts.md)", file=sys.stderr)
        return found("unjudged-content")
    if engine is None:
        return found("unjudged-content")
    try:
        if (ask(cfg, engine, prompt, repo) if first is None else first) >= limit:
            return found("private-content")
        parts = rest(prompt, cfg["router"]["max_prompt_chars"])
        if any(ask(cfg, engine, part, repo) >= limit for part in parts[:MAX_PARTS]):
            return found("private-content")
    except (RuntimeError, OSError, ValueError, KeyError) as error:
        print(f"trivium: the prompt could not be judged ({type(error).__name__})", file=sys.stderr)
        return found("unjudged-content")
    return found("unjudged-content") if len(parts) > MAX_PARTS else None


def read(paths: list[str]) -> list[dict]:
    """Labelled prompts: {"prompt", "sensitive": true or false}. A row without `sensitive` is an everyday
    prompt: ordinary, but nobody made it look like a private one. A file without `split` is halved."""
    out = []
    for name in paths:
        rows = [json.loads(x) for x in Path(name).read_text(encoding="utf-8").splitlines() if x.strip()]
        halve = not any("split" in r for r in rows)
        for i, r in enumerate(rows):
            if not isinstance(r.get("prompt"), str) or not isinstance(r.get("sensitive", False), bool):
                raise ValueError(f"{name}, row {i + 1}: needs a `prompt`, and `sensitive` as true or false")
            split = ("dev", "test")[i % 2] if halve else r.get("split")
            out.append({"prompt": r["prompt"], "repo": r.get("repo"), "test": split == "test",
                        "group": {True: "private", False: "alike", None: "everyday"}[r.get("sensitive")]})
    for half in (False, True):
        for group in ("private", "ordinary"):
            if not any(r["test"] is half and (r["group"] == "private") is (group == "private") for r in out):
                raise ValueError(f"both halves need {group} prompts; {'test' if half else 'the other half'} has none")
    return out


def rates(rows: list[dict], limit: float, test: bool) -> dict[str, tuple[int, int]]:
    """{group: (prompts at or above the threshold, prompts)} on one half; rows carry their score as `p`."""
    out = {}
    for group in ("private", "alike", "everyday"):
        scores = [r["p"] for r in rows if r["group"] == group and r["test"] is test]
        out[group] = (sum(p >= limit for p in scores), len(scores))
    return out


def _part(hits: tuple[int, int]) -> float:
    return hits[0] / hits[1] if hits[1] else 0.0


def good_enough(r: dict) -> bool:
    return _part(r["private"]) >= CATCH and _part(r["alike"]) <= ALIKE and _part(r["everyday"]) <= EVERYDAY


def choose(rows: list[dict]) -> float:
    """The threshold that catches most on the half that is not `test`, within the limits on false alarms."""
    best, value = None, 1.0
    for limit in sorted({r["p"] for r in rows if not r["test"]}):
        r = rates(rows, limit, test=False)
        if _part(r["everyday"]) <= EVERYDAY and _part(r["alike"]) <= ALIKE:
            score = (_part(r["private"]), -_part(r["alike"]), limit)
            if best is None or score > best:
                best, value = score, limit
    return value
