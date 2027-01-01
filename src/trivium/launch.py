"""Build the command line for a Claude Code or Codex target."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from . import config, guard, policy

WINDOWS = os.name == "nt"
SETTINGS_DIR = config.USER_CONFIG.parent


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
    system prompt costs ~24 s of prefill on a cold Mac, the bare question a fraction of a second. With
    `direct: true` it answers every prompt itself: a search server, for one, cannot run Claude Code."""
    return bool(target.get("base_url")) and (
        target.get("direct") is True or ((answers or {}).get("tools") or {}).get("choice") == "none")


def healthy(target: dict) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(base_url(target) + "/health", timeout=2) as r:
            return r.status == 200
    except (OSError, ValueError):
        return False


def reachable(cfg: dict, name: str, stay: bool = False) -> tuple[str, str | None]:
    """(target to use, note when it changed). A server that does not answer /health within two seconds, such
    as a Mac that is asleep, is swapped for its `fallback`. With stay, the prompt must stay local, so only
    the local model may take over; raises guard.LocalOnly when there is none."""
    t = cfg["targets"][name]
    if not t.get("base_url") or not (t.get("fallback") or stay) or healthy(t):
        return name, None
    if not stay:
        return t["fallback"], f"{name} unreachable, fell back to {t['fallback']}"
    local = guard.local_name(cfg)
    if local and cfg["targets"][local]["vendor"] == "local":
        return local, f"{name} unreachable, fell back to {local}"
    raise guard.LocalOnly(f"{name} does not answer and the prompt must stay local; nothing was sent")


def keep_local(cfg: dict, decision, only: str, found: str) -> str:
    """Send a decision that must stay local to `only`, or leave it with the private server the router chose.
    Returns the target. Raises guard.LocalOnly when nothing local answers."""
    chosen = cfg["targets"][decision.target]
    if chosen["vendor"] != "local" and guard.is_local(chosen):
        only = decision.target
    only, down = reachable(cfg, only, stay=True)
    policy.keep_local(decision, only, found, reads_files="base_url" in cfg["targets"][only])
    if down:
        decision.reason += f"; {down}"
    return only


def server_settings(target: dict) -> Path:
    """Claude Code settings that send every request to the target's Anthropic-compatible server, such as
    Splash on another Mac, instead of Anthropic. A file, so the key stays off the command line. The auth token
    and the empty API key keep Claude Code from sending your own Anthropic login or key there."""
    model = target["model"]
    env = {"ANTHROPIC_BASE_URL": base_url(target), "ANTHROPIC_AUTH_TOKEN": api_key(target), "ANTHROPIC_API_KEY": "",
           "ANTHROPIC_MODEL": model, "ANTHROPIC_DEFAULT_OPUS_MODEL": model, "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
           "ANTHROPIC_DEFAULT_HAIKU_MODEL": model, "ANTHROPIC_SMALL_FAST_MODEL": model,
           "CLAUDE_CODE_USE_BEDROCK": "0", "CLAUDE_CODE_USE_VERTEX": "0", "CLAUDE_CODE_USE_FOUNDRY": "0"}
    if guard.is_local(target):  # no telemetry or error reports about a prompt that stays with you
        env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    if context := target.get("context"):  # the server's window, so Claude Code compacts before it overflows
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(context)
    name = hashlib.sha256(json.dumps(target, sort_keys=True).encode()).hexdigest()[:12]
    path = SETTINGS_DIR / f"server-{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump({"env": env}, f)
    return path


def argv(target: dict, prompt: str, *, one_shot: bool, guarded: list[dict], stream: bool = False) -> list[str]:
    """guarded is what the guard found in this prompt. Every command for a cloud model is built here, so
    this is where a prompt that must stay local, or that nobody agreed to yet, is stopped. Only a direct answer
    from a server needs no command; session.Router.one_shot checks that one.

    stream=True (one-shot only) asks for the CLIs' JSON event streams; see stream.py."""
    from .stream import claude_flags

    vendor, model, effort = target["vendor"], target["model"], target.get("effort")
    guard.check(guarded, target)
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
