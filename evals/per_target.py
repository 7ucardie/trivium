"""Per wanted target: how often a router + correction model (5-fold CV, 10 repeats) routes right.

Usage: PYTHONPATH=src TRIVIUM_CALIBRATION=x TRIVIUM_CORRECTION=x TRIVIUM_TARGET_OVERRIDES=x \
  python evals/per_target.py <scores.jsonl> <name> <targets.yaml> [<name> <targets.yaml> ...]
"""
import json, collections, random, sys
from trivium import config, correct, policy
TIER = {"local": 0, "fast": 1, "mid": 2, "frontier": 3, "max": 4}
rows = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8")]
for name, path in zip(sys.argv[2::2], sys.argv[3::2]):
    cfg = config.load(__import__("pathlib").Path(path)); nocut = {**cfg, "min_confidence": {}}
    tier = lambda t: TIER[cfg["targets"][t]["tier"]]
    want = [policy.decide(cfg, {q: {"choice": c, "p": 1.0} for q, c in r["expect"].items()}).target for r in rows]
    n, hit, weak, strong, got = collections.Counter(), collections.Counter(), 0, 0, collections.Counter()
    for rep in range(10):
        idx = list(range(len(rows))); random.Random(rep).shuffle(idx)
        for k in range(5):
            test = idx[k::5]; ts = set(test)
            model = correct.fit([(rows[i]["probs"], rows[i]["expect"]) for i in idx if i not in ts], cfg["questions"])
            for i in test:
                g = policy.decide(nocut, policy.summarize(correct.apply(model, rows[i]["probs"]))).target
                w = want[i]; n[w] += 1; hit[w] += g == w
                if g != w:
                    got[(w, g)] += 1; weak += tier(g) < tier(w); strong += tier(g) > tier(w)
    total = sum(n.values())
    print(f"== {name}: right {sum(hit.values())/total:.1%}, too weak {weak/10:.1f}, too strong {strong/10:.1f} (per 255)")
    for t, c in n.most_common(): print(f"   {t:14} {c//10:3} prompts  {hit[t]/c:.0%}")
    print("   most common mistakes:", ", ".join(f"{a}->{b} {c/10:.1f}" for (a, b), c in got.most_common(4)))
