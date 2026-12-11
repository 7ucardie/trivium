"""Build the command line for a Claude Code or Codex target."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from .config import USER_CONFIG

WINDOWS = os.name == "nt"
SETTINGS_DIR = USER_CONFIG.parent


def resolve(cmd: list[str]) -> list[str]:
    """Windows only: make the command startable. CreateProcess finds only .exe files, and npm installs
    CLIs such as codex as .cmd shims. Run the shim's node script directly instead of the shim: a prompt
    passed through cmd.exe could inject commands."""
    if not WINDOWS:
        return cmd
    found = shutil.which(cmd[0])
    if not found:
        return cmd
    if found.lower().endswith(".exe"):
        return [found, *cmd[1:]]
    script = re.search(r'"%dp0%\\(node_modules\\[^"]+\.js)"', Path(found).read_text(errors="ignore"))
    node = shutil.which("node")
    if script and node:
        return [node, str(Path(found).parent / script.group(1)), *cmd[1:]]
    return cmd  # an unknown kind of shim: let the caller report it as not startable


def base_url(target: dict) -> str:
    """The server's root: Claude Code and our own calls add /v1/messages, so a trailing /v1 goes."""
    return re.sub(r"/v1/?$", "", target["base_url"].rstrip("/"))


def api_key(target: dict) -> str:
    return os.environ.get(target.get("api_key_env", "SPLASH_API_KEY")) or "none"  # an open server ignores it


def direct(target: dict, answers: dict | None) -> bool:
    """A server target answers a prompt that needs no tools itself, without Claude Code: its ~25K-token
    system prompt costs ~24 s of prefill on a cold Mac, the bare question a fraction of a second."""
    return bool(target.get("base_url")) and ((answers or {}).get("tools") or {}).get("choice") == "none"


def reachable(cfg: dict, name: str) -> tuple[str, str | None]:
    """A target with a base_url and a `fallback` is swapped for the fallback when its server does not
    answer /health within two seconds, such as a Mac that is asleep. Returns (target, note)."""
    import urllib.request

    t = cfg["targets"][name]
    if not (t.get("base_url") and t.get("fallback")):
        return name, None
    url = base_url(t) + "/health"
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            if r.status == 200:
                return name, None
    except OSError:
        pass
    return t["fallback"], f"{name} unreachable, fell back to {t['fallback']}"


def server_settings(target: dict) -> Path:
    """Claude Code settings that send every request to the target's Anthropic-compatible server, such as
    Splash on another Mac, instead of Anthropic: the env `splash claude` sets. A file, so the key stays
    off the command line; the auth token also keeps Claude Code from sending your claude.ai login there."""
    model = target["model"]
    env = {"ANTHROPIC_BASE_URL": base_url(target), "ANTHROPIC_AUTH_TOKEN": api_key(target), "ANTHROPIC_MODEL": model,
           "ANTHROPIC_DEFAULT_OPUS_MODEL": model, "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
           "ANTHROPIC_DEFAULT_HAIKU_MODEL": model, "ANTHROPIC_SMALL_FAST_MODEL": model,
           "CLAUDE_CODE_USE_BEDROCK": "0", "CLAUDE_CODE_USE_VERTEX": "0", "CLAUDE_CODE_USE_FOUNDRY": "0"}
    if context := target.get("context"):  # the server's window, so Claude Code compacts before it overflows
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(context)
    name = hashlib.sha256(f"{target['base_url']} {model}".encode()).hexdigest()[:12]
    path = SETTINGS_DIR / f"server-{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"env": env}, f)
    return path


def argv(target: dict, prompt: str, *, one_shot: bool, stream: bool = False) -> list[str]:
    """stream=True (one-shot only) asks for the CLIs' JSON event streams; see stream.py."""
    from .stream import claude_flags

    vendor, model, effort = target["vendor"], target["model"], target.get("effort")
    if vendor == "claude":
        cmd = ["claude", "--model", model]
        if target.get("base_url"):
            cmd += ["--settings", str(server_settings(target))]
        if effort:
            cmd += ["--effort", effort]
        if one_shot:
            cmd.append("-p")
            if stream:
                cmd += claude_flags()
        return cmd + [prompt]
    if vendor == "codex":
        cmd = ["codex", "exec"] if one_shot else ["codex"]
        if one_shot and stream:
            cmd.append("--json")
        cmd += ["-m", model]
        if effort:
            cmd += ["-c", f'model_reasoning_effort="{effort}"']
        return cmd + [prompt]
    raise ValueError(f"{vendor} targets are not launched as a CLI")
