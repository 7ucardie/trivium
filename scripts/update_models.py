"""Point the Claude targets in the shipped config at the newest model of their family.

Run by .github/workflows/update-models.yml, which opens a pull request with the result. By hand:

    ANTHROPIC_API_KEY=... uv run --no-project --with anthropic python scripts/update_models.py

Only `vendor: claude` targets change, and only to a higher version of the same family (haiku stays
haiku). Codex targets are left alone. Prints one line per change; changes nothing when all are current.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

CONFIG = Path(__file__).parent.parent / "src" / "trivium" / "targets.yaml"
# claude-haiku-5-5, claude-opus-5, and the dated form claude-haiku-4-5-20251001. Anything with more
# words in it (a preview, a variant) is not a release of the family and is skipped.
MODEL = re.compile(r"claude-([a-z]+)-(\d{1,2})(?:-(\d{1,2}))?(?:-\d{8})?")
TARGET = re.compile(r"(vendor: claude,.*?model: )(claude-[a-z0-9-]+)")


def version(model_id: str) -> tuple[str, tuple[int, int]] | None:
    """("haiku", (5, 5)) for claude-haiku-5-5; None for an id that is not a plain family release."""
    m = MODEL.fullmatch(model_id)
    return (m[1], (int(m[2]), int(m[3] or 0))) if m else None


def newest(current: str, available: list[str]) -> str:
    """The highest version of current's family among the available ids, or current itself."""
    mine = version(current)
    if not mine:
        return current
    best, name = mine[1], current
    for model_id in available:
        theirs = version(model_id)
        if theirs and theirs[0] == mine[0] and theirs[1] > best:
            best = theirs[1]
            name = f"claude-{theirs[0]}-{best[0]}" + (f"-{best[1]}" if best[1] else "")
    return name


def update(text: str, available: list[str]) -> tuple[str, list[str]]:
    changes = []

    def swap(m: re.Match) -> str:
        new = newest(m[2], available)
        if new != m[2]:
            changes.append(f"{m[2]} -> {new}")
        return m[1] + new

    return TARGET.sub(swap, text), changes


def main() -> int:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("update_models: ANTHROPIC_API_KEY is not set (in GitHub: a repository secret)", file=sys.stderr)
        return 1
    import anthropic

    available = [m.id for m in anthropic.Anthropic().models.list()]  # the SDK follows the pages
    if not available:
        print("update_models: the Models API returned no models", file=sys.stderr)
        return 1
    text, changes = update(CONFIG.read_text(encoding="utf-8"), available)
    if changes:
        CONFIG.write_text(text, encoding="utf-8", newline="")
    print("\n".join(f"- `{c}`" for c in changes) or "all Claude targets are current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
