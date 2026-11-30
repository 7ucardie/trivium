"""List what has appeared that could replace or improve the router, for a person to measure.

Run by .github/workflows/update-models.yml, which keeps one issue with the result. By hand:

    uv run --no-project --with pyyaml python scripts/check_candidates.py

Nothing here changes the config: a router model is only swapped after `ask eval` on the labelled
prompts (docs/how-to/measure-the-router.md). The script reports:
  - small models (2B to 12B by their name) from the makers in SOURCES that are not in KNOWN;
  - pinned things that moved: the Qwen and Laya weights, h2o-lightning-4b, semif, and two packages.
Prints Markdown, or nothing when there is no news. Exits 1 when a lookup failed.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
# (Hugging Face author, what a router-sized release is called there; group 1 is the size in billions).
SOURCES = [
    ("Qwen", r"Qwen\d+(?:\.\d+)?-(\d+(?:\.\d+)?)B"),
    ("h2oai", r"h2o-lightning-[a-z]*(\d+(?:\.\d+)?)b(?:-[a-z0-9-]+)?"),
    ("ggml-org", r"(?:Kev|Jev)-(\d+(?:\.\d+)?)B-GGUF"),
]
SIZES = (2, 12)  # billions of parameters: below 2B routed badly here, above 12B is too slow on a CPU
# Measured, or looked at and set aside. Add a model here once it has a row in evals/results.
KNOWN = {
    "Qwen/Qwen3.5-2B", "Qwen/Qwen3.5-4B", "Qwen/Qwen3.5-9B",  # evals/results/2026-11-17-model-comparison.md
    "h2oai/h2o-lightning-4b", "h2oai/h2o-lightning-4b-gguf",   # same file
    "ggml-org/Kev-4B-GGUF", "ggml-org/Kev-9B-GGUF",            # evals/results/2026-11-29-kev.md
}
# The weights of that h2o-lightning-4b measurement, by their content hash: commits that only touch the
# model card or the tokenizer files (659fc412 -> eea2706d) leave this unchanged and are no news.
H2O_WEIGHTS = ("h2oai/h2o-lightning-4b", "model.safetensors", "c9b6290d4c")


def get(url: str):
    headers = {"User-Agent": "trivium-check-candidates"}
    if "api.github.com" in url and os.environ.get("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
        return json.load(r)


def new_models(author: str, pattern: str, listing: list[dict]) -> list[str]:
    """Lines for the router-sized models in a Hugging Face listing that nobody has measured yet."""
    lines = []
    for model in listing:
        m = re.fullmatch(pattern, model["id"].split("/", 1)[1])
        if m and SIZES[0] <= float(m[1]) <= SIZES[1] and model["id"] not in KNOWN:
            lines.append(f"- [{model['id']}](https://huggingface.co/{model['id']}), "
                         f"published {model.get('createdAt', '')[:10]}")
    return lines


def moved(what: str, ours: str, theirs: str, link: str) -> list[str]:
    same = theirs.startswith(ours) or ours.startswith(theirs)
    return [] if same else [f"- {what}: Trivium uses `{ours[:12]}`, the newest is [`{theirs[:12]}`]({link})"]


def newer(ours: str, theirs: str) -> bool:
    def number(v):
        return [int(n) for n in re.findall(r"\d+", v)]
    return number(theirs) > number(ours)


def main() -> int:
    router = yaml.safe_load((ROOT / "src/trivium/targets.yaml").read_text(encoding="utf-8"))["router"]
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    semif = re.search(r"at commit\s+([0-9a-f]{40})", (ROOT / "src/trivium/_semif/__init__.py").read_text())[1]
    llama = re.search(r"llama-cpp-python==([\d.]+)", project)[1]
    laya_below = re.search(r"laya>=[\d.]+,<([\d.]+)", project)[1]
    hf = "https://huggingface.co/api/models"
    models, pins, failed = [], [], []

    def attempt(name, check):
        try:
            return check()
        except Exception as error:  # one site being down must not hide what the others say
            failed.append(f"{name}: {error}")
            return []

    for author, pattern in SOURCES:
        models += attempt(f"Hugging Face models of {author}", lambda: new_models(
            author, pattern, get(f"{hf}?author={author}&sort=createdAt&direction=-1&limit=100")))
    for what, repo, ours in [("Qwen weights", router["model"], router["revision"]),
                             ("Laya weights", router["laya_model"], router["laya_revision"])]:
        pins += attempt(what, lambda: moved(f"{what} `{repo}`", ours, get(f"{hf}/{repo}")["sha"],
                                            f"https://huggingface.co/{repo}/commits/main"))

    def h2o():
        repo, name, ours = H2O_WEIGHTS
        files = {f["path"]: (f.get("lfs") or {}).get("oid", "") for f in get(f"{hf}/{repo}/tree/main")}
        return moved(f"h2o-lightning-4b weights `{repo}/{name}` (content hash)", ours, files.get(name, "missing"),
                     f"https://huggingface.co/{repo}/commits/main")
    pins += attempt("h2o-lightning-4b weights", h2o)
    pins += attempt("semif", lambda: moved(
        "semif (vendored in `src/trivium/_semif`)", semif,
        get("https://api.github.com/repos/theoleecj/semif/commits/HEAD")["sha"],
        "https://github.com/theoleecj/semif/commits"))
    for package, ours, note in [("llama-cpp-python", llama, f"pinned at {llama}"),
                                ("laya", laya_below, f"allowed below {laya_below}")]:
        def check(package=package, ours=ours, note=note):
            latest = get(f"https://pypi.org/pypi/{package}/json")["info"]["version"]
            return [f"- `{package}` {latest} is out ({note})"] if newer(ours, latest) else []
        pins += attempt(f"PyPI {package}", check)

    if models:
        print("### Models nobody has measured yet\n\n" + "\n".join(models) + "\n")
    if pins:
        print("### Pinned versions that have moved\n\n" + "\n".join(pins) + "\n")
    for line in failed:
        print(f"check_candidates: could not check {line}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
