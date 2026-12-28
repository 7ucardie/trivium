"""The router as a service: decide, choose, run and rate. Shared by the terminal app and the dashboard.

The one-shot `ask` command keeps its own flow in cli.py; this module is for front ends that stay open
and talk about one decision at a time by its id.
"""

from __future__ import annotations

import http.client
import json
import os
import shlex
import stat
import subprocess
import time
from pathlib import Path

from . import cli, config, guard, judge, launch, log, policy, state, status, stream

LAUNCH_DIR = log.LOG.parent / "launch"


class Router:
    def __init__(self, cfg: dict | None = None, engine=None):
        self.cfg = cfg or config.load()
        self.name = cli.backend_name(self.cfg)
        self._engine = engine

    @property
    def engine(self):
        if self._engine is None:
            self._engine = cli.backend(self.cfg)
        return self._engine

    def local_ok(self) -> bool:
        return config.answers_locally(self.cfg)

    def target_info(self, name: str) -> dict:
        t, url = self.cfg["targets"][name], self.cfg["router"].get("url")
        where = f"your own machine {url}" if url and t["vendor"] == "local" else guard.where(t)
        return {"name": name, "vendor": t["vendor"], "model": t["model"], "tier": t["tier"],
                "effort": t.get("effort"), "stays_local": guard.is_local(t), "where": where}

    def decide(self, prompt: str, cwd: str) -> dict:
        """Route a prompt, log the decision, and return it with the likeliest alternatives."""
        prompt = prompt.strip()
        if not prompt:
            raise ValueError("empty prompt")
        cwd = str(Path(cwd).expanduser().resolve())
        if not Path(cwd).is_dir():
            raise ValueError(f"not a directory: {cwd}")
        if self.cfg["router"].get("url"):
            self.engine  # connects first, because that decides whether a local model can answer
        # Before anything else: what the guard removes must not reach the router, the log or a model.
        prompt, guarded = guard.apply(self.cfg, prompt, cwd)
        only = guard.local_target(self.cfg, guarded)
        repo = state.repo_name(cwd)
        decision, elapsed = cli.route(self.cfg, self.engine, guard.for_router(self.cfg, prompt), repo, self.name)
        routed = decision.target
        if judge.enabled(self.cfg):
            engine = self.engine if decision.answers else None  # the router failed: nothing to judge with
            if found := judge.look(self.cfg, engine, prompt, repo, decision.private):
                guarded = [*guarded, found]
                only = guard.local_target(self.cfg, guarded)
        if only:
            if not decision.answers:
                raise guard.LocalOnly("the router failed and the prompt must stay local; nothing was sent")
            only = launch.keep_local(self.cfg, decision, only, guard.describe(guard.local_only(guarded), verb=False))
        else:
            decision.target, down = launch.reachable(self.cfg, decision.target)
            if down:
                decision.reason += f"; {down}"
        if not self.local_ok() and self.cfg["targets"][decision.target]["vendor"] == "local":
            decision.target = policy.via(self.cfg, decision.target, "claude")
        alternatives = []
        for name, p in [(only, 1.0)] if only else policy.alternatives(self.cfg, decision.answers):
            if not self.local_ok() and self.cfg["targets"][name]["vendor"] == "local":
                name = policy.via(self.cfg, name, "claude")
            if name not in [a["name"] for a in alternatives]:
                alternatives.append({**self.target_info(name), "p": round(p, 4)})
        decision_id = log.append({
            "type": "decision", "prompt": guard.for_log(self.cfg, prompt, guarded), "cwd": cwd, "repo": repo, "backend": self.name,
            "answers": decision.answers, "scores": decision.scores, "routed": routed,
            "target": decision.target, "reason": decision.reason, "via": None, "manual": False, "one_shot": False,
            "route_ms": round(elapsed * 1000, 1), "guard": guarded, "kept_local": bool(only),
        })
        return {
            "id": decision_id, "prompt": prompt, "cwd": cwd, "repo": repo, "routed": routed,
            "target": self.target_info(decision.target), "reason": decision.reason,
            "unsure": decision.unsure, "answers": decision.answers,
            "alternatives": alternatives[:4], "route_ms": round(elapsed * 1000, 1), "guard": guarded,
            "kept_local": bool(only), "needs_approval": self.approval(guarded),
        }

    def approval(self, guarded: list[dict]) -> dict | None:
        """What a person must agree to before any cloud model gets the prompt, and what they may choose."""
        cloud = {"vendor": "any", "model": None}
        waiting = guard.pending(guarded, cloud)
        if not waiting:
            return None
        local = ["local"] if guard.can_stay_local(self.cfg) else []
        return {"found": guard.describe(waiting, verb=False), "choices": local + guard.choices(guarded, cloud)}

    def approve(self, d: dict, target: str, choice: str) -> str:
        """Carry out what a person chose for this decision, in place. Returns the target to run."""
        info = self.cfg["targets"][target]
        if not guard.pending(d["guard"], info):
            raise ValueError("nothing to approve for this target")
        if choice == "local":
            if not guard.can_stay_local(self.cfg):
                raise ValueError("this setup has no local model that can answer")
            target, _ = launch.reachable(self.cfg, guard.local_name(self.cfg), stay=True)
        else:
            d["prompt"], d["guard"] = guard.settle(self.cfg, d["prompt"], d["guard"], choice, info)
        d["needs_approval"] = self.approval(d["guard"])
        log.append({"type": "approval", "decision": d["id"], "choice": choice, "target": target})
        return target

    def pick(self, decision_id: str, target: str) -> dict:
        """Record that a different target than the router's was chosen for this decision."""
        name = policy.resolve_to(self.cfg, target)
        log.append({"type": "pick", "decision": decision_id, "target": name})
        return self.target_info(name)

    def rate(self, decision_id: str, verdict: str, should: str | None = None) -> None:
        if verdict not in ("good", "bad"):
            raise ValueError("verdict must be good or bad")
        should = policy.resolve_to(self.cfg, should) if should else None
        log.append({"type": "feedback", "decision": decision_id, "verdict": verdict, "should": should})

    def command(self, target: str, prompt: str, one_shot: bool, guarded: list[dict]) -> list[str] | None:
        """The CLI command for a target, or None for the local model."""
        info = self.cfg["targets"][target]
        return None if info["vendor"] == "local" else launch.argv(
            info, prompt, one_shot=one_shot, guarded=guarded)

    def direct(self, target: str, answers: dict | None) -> bool:
        """Whether this target answers the prompt over its API instead of in Claude Code."""
        return launch.direct(self.cfg["targets"][target], answers)

    def one_shot(self, target: str, prompt: str, cwd: str, guarded: list[dict], answers: dict | None = None):
        """Yield (kind, text) events for a one-shot answer: "text", "status" or "error" (see stream.py).
        answers: the router's, so a server answers a prompt that needs no tools directly."""
        info = self.cfg["targets"][target]
        if info["vendor"] == "local":
            yield "status", "answering with the local model"
            try:
                for chunk in self.engine.generate(prompt):
                    yield "text", chunk
            except (OSError, http.client.HTTPException) as error:  # a router on another machine went away
                yield "error", f"the local model stopped answering: {error}"
            return
        if launch.direct(info, answers):
            guard.check(guarded, info)  # no command is built, so launch.argv does not check it
            yield from self._direct(info, prompt)
            return
        cmd = launch.argv(info, prompt, one_shot=True, guarded=guarded, stream=True)
        parse = stream.claude_events if info["vendor"] == "claude" else stream.codex_events
        yield "status", f"starting {cmd[0]} ({info['model']})"
        errored = False
        try:
            with subprocess.Popen(launch.resolve(cmd), cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, bufsize=1) as proc:
                for kind, text in parse(proc.stdout):
                    errored = errored or kind == "error"
                    yield kind, text
                code = proc.wait()
        except FileNotFoundError:
            yield "error", f"`{cmd[0]}` is not on PATH"
            return
        if code and not errored:
            yield "error", f"{cmd[0]} exited with code {code}"

    def _direct(self, info: dict, prompt: str):
        import urllib.error
        import urllib.request

        body = json.dumps({"model": info["model"], "max_tokens": 8192, "stream": True,
                           "messages": [{"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request(launch.base_url(info) + "/v1/messages", body, {
            "content-type": "application/json", "anthropic-version": "2023-06-01",
            "authorization": f"Bearer {launch.api_key(info)}"})
        yield "status", f"asking {info['model']} directly (no tools needed)"
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                yield from stream.anthropic_events(line.decode("utf-8", "replace") for line in r)
        except urllib.error.HTTPError as error:
            yield "error", f"{info['base_url']} answered {error.code}: {error.read()[:200].decode('utf-8', 'replace')}"
        except (OSError, http.client.HTTPException) as error:
            yield "error", f"{info['base_url']} did not answer: {error}"

    def open_in_terminal(self, target: str, prompt: str, cwd: str, guarded: list[dict]) -> Path | None:
        """Open a new terminal window running the interactive CLI for this target in cwd."""
        cmd = self.command(target, prompt, one_shot=False, guarded=guarded)
        if cmd is None:
            raise ValueError("the local model has no interactive session; use a one-shot answer")
        if os.name == "nt":
            # A new console window; the arguments go straight to the program, so no script to quote.
            try:
                subprocess.Popen(launch.resolve(cmd), cwd=cwd, creationflags=subprocess.CREATE_NEW_CONSOLE)
            except FileNotFoundError:
                raise RuntimeError(f"`{cmd[0]}` is not on PATH") from None
            return None
        script = launch_script(cmd, cwd)
        app = self.cfg["router"].get("terminal_app", "Terminal")
        subprocess.run(["open", "-a", app, str(script)], check=True)
        return script


def launch_script(cmd: list[str], cwd: str) -> Path:
    """A .command file that cds into the project and runs the CLI; every argument is shell-quoted."""
    LAUNCH_DIR.mkdir(parents=True, exist_ok=True)
    path = LAUNCH_DIR / f"{int(time.time() * 1000)}.command"
    path.write_text(
        "#!/bin/bash\n"
        f"cd {shlex.quote(cwd)} || exit 1\n"
        f"rm -f {shlex.quote(str(path))}\n"  # one use only; the command line holds the prompt
        f"exec {shlex.join(cmd)}\n"
    )
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def recent_projects(limit: int = 12) -> list[str]:
    """Directories from the config's `projects` list, then the most recent ones in the log."""
    cfg = config.load()
    seen: list[str] = []
    for p in cfg.get("projects") or []:
        p = str(Path(p).expanduser())
        if Path(p).is_dir() and p not in seen:
            seen.append(p)
    for d in status.recent_decisions(log.LOG, 200):
        cwd = d.get("cwd")
        if cwd and cwd not in seen and Path(cwd).is_dir() and not cwd.startswith(("/tmp", "/private/")):
            seen.append(cwd)
    home = os.path.expanduser("~")
    if home not in seen:
        seen.append(home)
    return seen[:limit]
