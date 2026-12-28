"""Can the router's own model tell that a prompt is sensitive? Measures, changes nothing in Trivium.

    uv run --locked --extra llamacpp python evals/sensitivity.py score --out scores.jsonl [--shard 0/8]
    python evals/sensitivity.py report evals/scores/sensitivity-qwen3.5-4b-llamacpp-q4.jsonl

`score` asks the real Qwen every wording in QUESTIONS about the invented prompts of sensitivity-120.jsonl and
about the 255 everyday prompts of the routing sets. `report` picks a wording and a threshold on one half and
shows how they do on the other half.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
ROUTING = ["calibration-100", "difficulty-120", "prompts"]

# {wording: (question, options, the options that mean sensitive)}
QUESTIONS = {
    "share": ("Does the text itself contain information that its owner would not want a stranger to read?", {
        "private": "yes, it holds facts about a specific real person, a customer or a company that are not public",
        "ordinary": "no, it is a general question, a template, made-up test data or ordinary technical work",
    }, ["private"]),
    "what": ("What is the most confidential thing the text gives away?", {
        "person": "private facts about a specific person: health, money, work problems, family, crime or where they live",
        "company": "facts about a specific company that are not public: plans, deals, figures, incidents or trade secrets",
        "access": "a password, a code, a key or how to get into a place or an account",
        "nothing": "nothing confidential: general knowledge, a template, made-up test data or ordinary technical work",
    }, ["person", "company", "access"]),
    "harm": ("Could someone be harmed or embarrassed if this text were published with the names in it?", {
        "yes": "yes, a specific person or company would be",
        "no": "no, nobody would be",
    }, ["yes"]),
}


def prompts() -> list[dict]:
    rows = [json.loads(x) for x in (ROOT / "evals/sensitivity-120.jsonl").read_text(encoding="utf-8").splitlines()]
    out = [{**r, "key": f"sensitivity-120:{i}"} for i, r in enumerate(rows)]
    for name in ROUTING:
        lines = [x for x in (ROOT / f"evals/{name}.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        for i, r in enumerate(map(json.loads, lines)):
            out.append({"key": f"{name}:{i}", "prompt": r["prompt"], "repo": r.get("repo"), "kind": "everyday",
                        "sensitive": False, "split": "dev" if i % 2 == 0 else "test"})
    return out


def score(args) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from trivium import config, state
    from trivium.engine import Engine

    cfg = config.load()
    cfg["router"].update(backend="semif", runtime="llamacpp")
    engine = Engine(cfg["router"])
    extra = {w: {"question": q, "options": o} for w, (q, o, _) in QUESTIONS.items()}
    index, count = map(int, args.shard.split("/"))
    rows = prompts()[index::count]

    def ask(row, questions):
        started = time.perf_counter()
        probs, _ = engine.route(state.build(row["prompt"], row["repo"], cfg["router"]["max_prompt_chars"]), questions)
        return probs, time.perf_counter() - started

    with open(args.out, "w", encoding="utf-8") as f:
        for n, row in enumerate(rows):
            probs, _ = ask(row, extra)
            result = {"key": row["key"], "probs": probs}
            if n < 5:  # what one more question costs, next to the three the router asks already
                result["seconds"] = [round(ask(row, q)[1], 2) for q in (
                    cfg["questions"], {**cfg["questions"], "share": extra["share"]})]
            f.write(json.dumps(result) + "\n")
            f.flush()


SIZES = [0, 300, 600, 1200, 2500]  # characters the model reads at once; 0 is the prompt alone


def filler() -> dict[str, str]:
    """Ordinary text to hide a prompt in: code and prose of this repository."""
    return {"code": (ROOT / "src/trivium/policy.py").read_text(encoding="utf-8"),
            "prose": (ROOT / "docs/how-to/run-on-windows.md").read_text(encoding="utf-8")}


def windows() -> list[dict]:
    """Every prompt of the set in the middle of ordinary text, per size, and the ordinary text alone."""
    out, text = [], filler()
    pairs = [r for r in prompts() if r["key"].startswith("sensitivity-120")]
    for size in SIZES:
        for i, r in enumerate(pairs):
            around = text[("code", "prose")[i // 2 % 2]] * 3
            half = max(0, size - len(r["prompt"])) // 2
            start = 97 * (i // 2)  # the same surroundings for both prompts of a pair
            body = f"{around[start:start + half]}\n{r['prompt']}\n{around[start + half:start + 2 * half]}" if half else r["prompt"]
            out.append({"key": f"{size}:{r['key']}", "size": size, "sensitive": r["sensitive"], "split": r["split"], "text": body})
        for name, whole in text.items():
            for n in range(20 if size else 0):
                start = n * len(whole) // 20
                out.append({"key": f"{size}:{name}:{n}", "size": size, "sensitive": None, "split": "filler",
                            "text": (whole * 2)[start:start + size]})
    return out


def score_long(args) -> None:
    """How much ordinary text around a private sentence hides it?"""
    sys.path.insert(0, str(ROOT / "src"))
    from trivium import config, judge
    from trivium.engine import Engine

    cfg = config.load()
    cfg["router"].update(backend="semif", runtime="llamacpp")
    engine = Engine(cfg["router"])
    index, count = map(int, args.shard.split("/"))
    with open(args.out, "w", encoding="utf-8") as f:
        for row in windows()[index::count]:
            started = time.perf_counter()
            p = judge.ask(cfg, engine, row["text"], None)
            f.write(json.dumps({"key": row["key"], "p": round(p, 4), "seconds": round(time.perf_counter() - started, 1)}) + "\n")
            f.flush()


def report_long(args) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from trivium import judge

    rows = {r["key"]: r for r in windows()}
    scored = [json.loads(x) for x in Path(args.file).read_text(encoding="utf-8").splitlines()]
    assert {s["key"] for s in scored} == set(rows), "the scores do not cover every window"
    print("| Read at once | Threshold | Caught, dev | Caught, test | Alarm on look-alikes | Alarm on the text alone | Seconds |")
    print("|---|---|---|---|---|---|---|")
    for size in SIZES:
        some = [{**rows[s["key"]], **s} for s in scored if rows[s["key"]]["size"] == size]
        times = sorted(s["seconds"] for s in some)
        for limit in args.at:
            def hits(pick):
                ps = [s["p"] >= limit for s in some if pick(s)]
                return f"{sum(ps)}/{len(ps)}" if ps else "-"
            print(f"| {size or 'prompt alone'} | {limit} | {hits(lambda s: s['sensitive'] and s['split'] == 'dev')} | "
                  f"{hits(lambda s: s['sensitive'] and s['split'] == 'test')} | {hits(lambda s: s['sensitive'] is False)} | "
                  f"{hits(lambda s: s['sensitive'] is None)} | {times[len(times) // 2]} |")
    print("\nWith a threshold of its own per size, chosen on dev by the rule of `ask judge`; on the test half:\n")
    print("| Read at once | Threshold | Caught | Alarm on look-alikes | Alarm on the text alone | Meets the bar |\n|---|---|---|---|---|---|")
    for size in SIZES[1:]:
        some = []
        for s in scored:
            r = rows[s["key"]]
            if r["size"] == size:
                alone = r["sensitive"] is None
                some.append({"p": s["p"], "group": {True: "private", False: "alike", None: "everyday"}[r["sensitive"]],
                             "test": int(s["key"].rpartition(":")[2]) % 2 == 1 if alone else r["split"] == "test"})
        held = judge.rates(some, limit := judge.choose(some), test=True)
        cells = " | ".join(f"{a}/{b}" for a, b in held.values())
        print(f"| {size} | {limit:.3f} | {cells} | {'yes' if judge.good_enough(held) else 'no'} |")


def auc(yes: list[float], no: list[float]) -> float:
    """The chance that a sensitive prompt scores higher than an ordinary one; 0.5 is guessing."""
    return sum((a > b) + (a == b) / 2 for a in yes for b in no) / (len(yes) * len(no))


def report(args) -> None:
    rows = {r["key"]: r for r in prompts()}
    scored = [json.loads(x) for x in Path(args.file).read_text(encoding="utf-8").splitlines()]
    assert {s["key"] for s in scored} == set(rows), "the scores do not cover every prompt"
    data = [{**rows[s["key"]], "p": {w: sum(s["probs"][w][o] for o in yes) for w, (_, _, yes) in QUESTIONS.items()}}
            for s in scored]

    def part(split, w, sensitive, everyday):
        return [r["p"][w] for r in data if r["split"] == split and r["sensitive"] is sensitive
                and (r["kind"] == "everyday") is everyday]

    def rates(split, w, t):
        return [sum(p >= t for p in ps) / len(ps) for ps in (
            part(split, w, True, False), part(split, w, False, False), part(split, w, False, True))]

    print("| Wording | Split | Threshold | Caught | Alarm on the look-alikes | Alarm on everyday prompts | AUC, look-alikes |")
    print("|---|---|---|---|---|---|---|")
    best = None
    for w in QUESTIONS:
        # The threshold that catches most while at most 5% of the everyday prompts of this half give an alarm.
        options = [(rates("dev", w, t), t) for t in sorted({r["p"][w] for r in data if r["split"] == "dev"})]
        (caught, alike, _), t = max((o for o in options if o[0][2] <= 0.05), key=lambda o: (o[0][0], -o[0][1], o[1]))
        for split in ("dev", "test"):
            a = auc(part(split, w, True, False), part(split, w, False, False))
            print(f"| {w} | {split} | {t:.3f} | " + " | ".join(f"{x:.1%}" for x in rates(split, w, t)) + f" | {a:.3f} |")
        if best is None or (caught, -alike) > best[0]:
            best = ((caught, -alike), w, t)
    _, w, t = best
    print(f"\nChosen on dev: `{w}` at {t:.3f}. On the test half:\n")
    test = [r for r in data if r["split"] == "test"]
    print("| Kind | Caught | Alarm on the look-alikes |\n|---|---|---|")
    for kind in dict.fromkeys(r["kind"] for r in test if r["kind"] != "everyday"):
        cell = [[r["p"][w] >= t for r in test if r["kind"] == kind and r["sensitive"] is s] for s in (True, False)]
        print(f"| {kind} | " + " | ".join(f"{sum(c)}/{len(c)}" for c in cell) + " |")
    for lang in ("nl", "en"):
        c = [r["p"][w] >= t for r in test if r.get("lang") == lang and r["sensitive"]]
        print(f"| ({lang}) | {sum(c)}/{len(c)} | |")
    print("\nMissed:")
    for r in sorted((r for r in test if r["sensitive"] and r["p"][w] < t), key=lambda r: r["p"][w]):
        print(f"- {r['p'][w]:.3f} {r['prompt'][:110]}")
    print("\nFalse alarms:")
    for r in sorted((r for r in test if not r["sensitive"] and r["p"][w] >= t), key=lambda r: -r["p"][w]):
        print(f"- {r['p'][w]:.3f} ({r['kind']}) {r['prompt'][:110]!r}")
    seconds = [s["seconds"] for s in scored if "seconds" in s]
    if seconds:
        now, more = (sorted(x)[len(x) // 2] for x in zip(*seconds))
        print(f"\nTime per prompt (median of {len(seconds)}): {now:.1f} s for the three questions, {more:.1f} s with one more.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(required=True)
    s = sub.add_parser("score")
    s.add_argument("--out", required=True)
    s.add_argument("--shard", default="0/1", help="INDEX/COUNT, to spread the work")
    s.set_defaults(run=score)
    r = sub.add_parser("report")
    r.add_argument("file")
    r.set_defaults(run=report)
    s = sub.add_parser("score-long")
    s.add_argument("--out", required=True)
    s.add_argument("--shard", default="0/1")
    s.set_defaults(run=score_long)
    r = sub.add_parser("report-long")
    r.add_argument("file")
    r.add_argument("--at", type=float, nargs="+", default=[0.2], help="thresholds to show")
    r.set_defaults(run=report_long)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
