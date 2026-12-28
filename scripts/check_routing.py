"""Does the router still answer as it was measured? Routes stored prompts with the real Qwen on the CPU and
compares the scores with evals/scores/qwen3.5-4b-llamacpp-q4.jsonl. For after a dependency update.

    uv run --locked --extra llamacpp python scripts/check_routing.py --prompts 40

Downloads the pinned model (2.7 GB) the first time. Exits 1 when more than --allow of the prompts go to
another target. Small shifts are normal: another CPU rounds differently.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "src"))

from trivium import cli, config, policy, state  # noqa: E402
from trivium.engine import Engine  # noqa: E402

STORED = ROOT / "evals/scores/qwen3.5-4b-llamacpp-q4.jsonl"


def source(key: str) -> dict:
    """The labelled prompt a score belongs to: the score files leave out the repository it was typed in."""
    name, _, index = key.rpartition(":")
    lines = (ROOT / f"evals/{name}.jsonl").read_text(encoding="utf-8").splitlines()
    return json.loads([x for x in lines if x.strip()][int(index)])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--prompts", type=int, default=40)
    parser.add_argument("--allow", type=float, default=0.05, help="part of the prompts that may change target")
    args = parser.parse_args()
    cfg = config.load()
    cfg["router"].update(backend="semif", runtime="llamacpp")
    rows = [json.loads(x) for x in STORED.read_text(encoding="utf-8").splitlines()]
    rows = rows[:: max(1, len(rows) // args.prompts)][: args.prompts]
    engine = Engine(cfg["router"])
    print(f"loaded in {engine.load_seconds:.0f} s", flush=True)
    moved, shifts, started = [], [], time.perf_counter()
    for row in rows:
        repo = source(row["key"]).get("repo")
        probs, _ = engine.route(state.build(row["prompt"], repo, cfg["router"]["max_prompt_chars"]), cfg["questions"])
        shifts.append(max(abs(probs[q][o] - p) for q, options in row["probs"].items() for o, p in options.items()))
        was, now = (policy.decide(cfg, cli.answers_for(cfg, "semif", p)).target for p in (row["probs"], probs))
        if was != now:
            moved.append(f"{row['key']}: {was} -> {now} (largest shift {shifts[-1]:.3f})")
    shifts.sort()
    print(f"{len(rows)} prompts, {(time.perf_counter() - started) / len(rows):.1f} s each\n"
          f"another target: {len(moved)}\nlargest shift per prompt: median {shifts[len(shifts) // 2]:.3f}, "
          f"max {shifts[-1]:.3f}")
    print("\n".join(moved))
    return 1 if len(moved) > args.allow * len(rows) else 0


if __name__ == "__main__":
    sys.exit(main())
