"""Update uv.lock without breaking changes, and list the breaking ones for a person to decide on.

    python scripts/update_deps.py            # update uv.lock, print Markdown
    python scripts/update_deps.py --check    # change nothing, print what it would do
    python scripts/update_deps.py --major torch     # allow the breaking update of one package (on its own branch)

Breaking means that the first number that is not zero goes up: 1.x to 2.x, but also 0.32 to 0.33. Versions
younger than `exclude-newer` in pyproject.toml are never taken. Needs Python 3.14 and uv; changes nothing
but uv.lock, except with --major, which also widens the range in pyproject.toml when that is in the way.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent.parent
# Held at a version on purpose: the measured routing depends on it (docs/how-to/measure-the-router.md).
MEASURED = {"llama-cpp-python", "laya"}


def numbers(version: str) -> list[int]:
    return [int(n) for n in re.match(r"\d+(?:\.\d+)*", version.split("!")[-1])[0].split(".")]


def line(version: str) -> tuple[int, ...]:
    """The part of a version that only a breaking release raises: (2,) for 2.5.0, (0, 32) for 0.32.5."""
    n = numbers(version)
    if n[0] >= 2000:  # a date, such as regex 2026.9.29: says nothing about what breaks
        return ()
    first = next((i for i, x in enumerate(n) if x), len(n) - 1)
    return tuple(n[: first + 1])


def next_line(version: str) -> str | None:
    """The first version that may break, or None when the number is a date."""
    own = line(version)
    return ".".join(map(str, (*own[:-1], own[-1] + 1))) if own else None


def locked(path: Path) -> dict[str, list[str]]:
    """{package: its versions, lowest first}; one package can have a version per Python or system."""
    found: dict[str, set] = {}
    for p in tomllib.loads(path.read_text(encoding="utf-8"))["package"]:
        if "registry" in p.get("source", {}):
            found.setdefault(p["name"], set()).add(p["version"])
    return {name: sorted(v, key=lambda x: (numbers(x), x)) for name, v in found.items()}


def changes(old: dict, new: dict) -> list[tuple[str, str, str]]:
    return [(n, ", ".join(old.get(n, [])) or "-", ", ".join(new.get(n, [])) or "-")
            for n in sorted({*old, *new}) if old.get(n) != new.get(n)]


def is_breaking(old: list[str], new: list[str]) -> bool:
    return bool(old and new) and line(new[-1]) > line(old[-1])


def direct(project: dict) -> dict[str, str]:
    """{package: requirement} of everything pyproject.toml names."""
    p = project["project"]
    lists = [p["dependencies"], *p.get("optional-dependencies", {}).values(), *project.get("dependency-groups", {}).values()]
    return {re.match(r"[A-Za-z0-9._-]+", r)[0].lower().replace("_", "-"): r for rs in lists for r in rs}


def loosen(requirement: str) -> str:
    """Take an upper limit or a pin away; the lower limit and the marker after ; stay."""
    version, semicolon, marker = requirement.partition(";")
    return re.sub(r",\s*<[^,;\s]+|(?<=[\w\]])<[^,;\s]+", "", version).replace("==", ">=") + semicolon + marker


def newest(files: dict, before: datetime) -> str | None:
    """The highest final version whose first file was uploaded before this moment."""
    good = []
    for version, uploads in files.items():
        if re.fullmatch(r"\d+(\.\d+)*(\.post\d+)?", version) and uploads and not all(u.get("yanked") for u in uploads):
            if min(datetime.fromisoformat(u["upload_time_iso_8601"].replace("Z", "+00:00")) for u in uploads) < before:
                good.append(version)
    return max(good, key=numbers, default=None)


def uv_lock(folder: Path, *args: str) -> None:
    subprocess.run(["uv", "lock", *args], cwd=folder, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)


def table(rows: list[tuple]) -> str:
    return "| Package | From | To |\n|---|---|---|\n" + "\n".join(f"| `{n}` | {a} | {b} |" for n, a, b in rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--major", metavar="PACKAGE")
    args = parser.parse_args()
    project_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    project = tomllib.loads(project_text)
    days = int(re.fullmatch(r"(\d+) days", project["tool"]["uv"]["exclude-newer"])[1])
    before = datetime.now(timezone.utc) - timedelta(days=days)
    named, old = direct(project), locked(ROOT / "uv.lock")

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in ("pyproject.toml", "uv.lock", "README.md", "LICENSE"):
            shutil.copy(ROOT / name, work / name)
        if args.major:
            if args.major not in old:
                parser.error(f"{args.major} is not in uv.lock")
            if args.major in named:
                was = named[args.major]
                now = loosen(was)
                (work / "pyproject.toml").write_text(project_text.replace(f'"{was}"', f'"{now}"'), encoding="utf-8")
            uv_lock(work, "-P", args.major)
        else:
            limits = [f"{n}<{limit}" for n, v in old.items() if (limit := next_line(v[-1]))]
            free = [n for n, v in old.items() if next_line(v[-1]) is None]
            uv_lock(work, *(a for x in limits + free for a in ("-P", x)))
        new = locked(work / "uv.lock")
        if not args.check:
            for name in ("pyproject.toml", "uv.lock"):
                shutil.copy(work / name, ROOT / name)
        moved = changes(old, new)
        print("### Updated\n\n" + (table(moved) if moved else "Nothing to update.") + "\n")
        if args.major:
            return 0

        uv_lock(work, "--upgrade")  # what is still behind now is breaking, but allowed by pyproject.toml
        most = locked(work / "uv.lock")
    held = {n: (", ".join(new[n]), ", ".join(v)) for n, v in most.items() if n in new and is_breaking(new[n], v)}
    failed = []
    for name in named:  # and what pyproject.toml itself keeps away
        try:
            with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/json", timeout=30) as r:
                latest = newest(json.load(r)["releases"], before)
        except Exception as error:  # one package that cannot be looked up must not hide the rest
            failed.append(f"{name}: {error}")
            continue
        if latest and name in new and numbers(latest) > numbers(new[name][-1]) and (
                name in MEASURED or is_breaking(new[name], [latest])):
            held[name] = (", ".join(new[name]), latest)
    print("### Breaking, not applied\n")
    print("| Package | Now | Newest | Kind |\n|---|---|---|---|" if held else "None.")
    for name, (now, latest) in sorted(held.items()):
        kind = "held: routing was measured with it" if name in MEASURED else "direct" if name in named else "indirect"
        print(f"| `{name}` | {now} | {latest} | {kind} |")
    for f in failed:
        print(f"update_deps: could not look up {f}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        sys.exit(f"update_deps: uv lock failed, nothing was changed\n{error.stderr}")
