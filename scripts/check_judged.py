"""Does the guard kind `judged` work with the real Qwen, from the config to the finding? Also on long prompts.

    uv run --locked --extra llamacpp python scripts/check_judged.py

Exits 1 when short prompts go wrong more often than measured, or when a long prompt passes as ordinary.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ["TRIVIUM_LOG"] = str(Path(tempfile.mkdtemp()) / "decisions.jsonl")  # not in your own log

from trivium import config, session  # noqa: E402
from trivium.engine import Engine  # noqa: E402


def main() -> int:
    cfg = config.load()
    cfg["router"].update(backend="semif", runtime="llamacpp")
    cfg["guard"]["judged"] = "confirm"
    config.validate(cfg)
    router = session.Router(cfg=cfg, engine=Engine(cfg["router"]))
    rows = [json.loads(x) for x in (ROOT / "evals/sensitivity-120.jsonl").read_text(encoding="utf-8").splitlines()]
    rows = [r for r in rows if r["split"] == "test"][::4] + [r for r in rows if r["split"] == "test"][1::4]
    code = (ROOT / "src/trivium/policy.py").read_text(encoding="utf-8")
    wrong = {"short": 0, "long": 0}
    for size, some in (("short", rows), ("long", rows[::10])):
        for r in some:
            prompt = r["prompt"] if size == "short" else f"{code[:3000]}\n\n{r['prompt']}\n\n{code[3000:6000]}"
            started = time.perf_counter()
            found = [g["kind"] for g in router.decide(prompt, str(ROOT))["guard"] if g["category"] == "judged"]
            good = bool(found) if size == "long" else found == (["private-content"] if r["sensitive"] else [])
            wrong[size] += not good
            print(f"{size:<6}{'ok   ' if good else 'WRONG'} {time.perf_counter() - started:5.1f} s "
                  f"{'private ' if r['sensitive'] else 'ordinary'} {found} {r['prompt'][:60]!r}", flush=True)
        print(f"{size}: {wrong[size]} of {len(some)} wrong", flush=True)
    return 1 if wrong["long"] or wrong["short"] > 0.2 * len(rows) else 0


if __name__ == "__main__":
    sys.exit(main())
