"""Clean a decision log that older versions wrote: keep of every prompt only what would be logged today."""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import guard


def _text(cfg: dict, text: str, cwd: str | None) -> str:
    try:
        safe, found = guard.apply(cfg, text, cwd)
    except guard.Blocked:
        return ""  # refused today, so nothing of it would be logged
    return guard.for_log(cfg, safe, found)


def record(cfg: dict, r: dict) -> dict:
    """The record with its prompt, or the note of a rating, as the guard would log it now."""
    r = dict(r)
    if isinstance(r.get("prompt"), str):
        r["prompt"] = _text(cfg, r["prompt"], r.get("cwd"))
    if isinstance(r.get("note"), str):
        r["note"] = _text(cfg, r["note"], None)
    return r


def _lines(cfg: dict, data: bytes, count: dict) -> bytes:
    out = []
    for line in data.split(b"\n"):
        if not line.strip():
            continue
        try:
            old = json.loads(line)
            if not isinstance(old, dict):
                raise ValueError("not a record")
        except ValueError:  # cut short: no reader can use it, and it may hold half a secret
            count["unreadable"] += 1
            continue
        new = record(cfg, old)
        count["records"] += 1
        if new != old:
            emptied = any(old.get(k) and not new.get(k) for k in ("prompt", "note"))
            count["emptied" if emptied else "redacted"] += 1
            line = json.dumps(new, ensure_ascii=False).encode()
        out.append(line + b"\n")
    return b"".join(out)


def clean(cfg: dict, path: Path, write: bool = False) -> dict:
    """Count what would change, and with write also change it. Leaves no copy of the old text."""
    count = {"records": 0, "redacted": 0, "emptied": 0, "unreadable": 0}
    path = path.resolve()  # a link stays a link
    with open(path, "rb") as old:
        data = _lines(cfg, old.read(), count)
        if not write:
            return count
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if os.name == "nt":  # Windows cannot replace a file that is open
                size = old.tell()
                old.close()
                if path.stat().st_size != size:
                    raise RuntimeError("the log changed while it was cleaned; run this again")
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        # `ask serve` may have added a decision to the old file in the meantime: carry it over.
        if not old.closed and (late := old.read()):
            with open(path, "ab") as f:
                f.write(_lines(cfg, late, count))
    return count
