"""Try this checkout end to end with the real model, for before a release:

    uv run python scripts/try_out.py

1. the router chooses as the README shows;
2. the local model answers;
3. a prompt that may be sensitive is asked about first: Enter sends nothing, `l` keeps it local.

It runs its own `ask serve` on a free port with the shipped config and a log of its own, so your config, log and
running server stay as they are. `claude` and `codex` are replaced by stand-ins: nothing can reach the cloud.
Exits 1 when a step fails. macOS and Linux; `--runtime llamacpp` routes only, because that runtime cannot answer.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import select
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
ASK = [sys.executable, "-c", "from trivium.cli import main; main()"]
PROMPTS = {  # the examples of the README: {prompt: target}
    "what does HTTP 409 mean": "local",
    "add retry with exponential backoff to the http client in server.py": "codex-sol",
}
SENSITIVE = "write a mail to jan@example.com"


class Try:
    def __init__(self, folder: Path, port: int, runtime: str):
        self.folder, self.port, self.failed = folder, port, 0
        cfg = yaml.safe_load((ROOT / "src/trivium/targets.yaml").read_text(encoding="utf-8"))
        cfg["router"].update(port=port, runtime=runtime)
        (folder / "plain.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        cfg["guard"]["contact"] = "confirm"
        (folder / "confirm.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        self.launched = folder / "launched"
        (folder / "bin").mkdir()
        for name in ("claude", "codex"):
            stand_in = folder / "bin" / name
            stand_in.write_text(f'#!/bin/sh\necho {name} >> "{self.launched}"\n', encoding="utf-8")
            stand_in.chmod(0o755)

    def env(self, config: str) -> dict:
        own = {name: str(self.folder / name.lower()) for name in (
            "TRIVIUM_LOG", "TRIVIUM_TOKEN_FILE", "TRIVIUM_ROUTER_TOKEN_FILE", "TRIVIUM_CALIBRATION",
            "TRIVIUM_CORRECTION", "TRIVIUM_TARGET_OVERRIDES", "TRIVIUM_JUDGED")}
        return {**os.environ, **own, "TRIVIUM_CONFIG": str(self.folder / f"{config}.yaml"),
                "PYTHONPATH": str(ROOT / "src"), "PATH": f"{self.folder / 'bin'}{os.pathsep}{os.environ['PATH']}"}

    def ask(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([*ASK, *args], cwd=ROOT, env=self.env("plain"), stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=300)

    def in_terminal(self, key: str, *args: str) -> tuple[int, str]:
        """(exit code, what was shown) of `ask` in a terminal of its own, with this key and Enter as the answer."""
        terminal, side = os.openpty()
        start = "import os, sys; os.login_tty(int(sys.argv[1])); os.execv(sys.argv[2], sys.argv[2:])"
        proc = subprocess.Popen([sys.executable, "-c", start, str(side), *ASK, *args], cwd=ROOT,
                                env=self.env("confirm"), pass_fds=[side])
        os.close(side)
        shown, answered, until = b"", False, time.monotonic() + 300
        try:
            while time.monotonic() < until:
                if not select.select([terminal], [], [], 1)[0]:
                    continue
                try:
                    data = os.read(terminal, 4096)
                except OSError:  # Linux: the program ended
                    break
                if not data:
                    break
                shown += data
                if not answered and b"send nothing: " in shown:
                    os.write(terminal, key.encode() + b"\n")
                    answered = True
            else:
                proc.kill()
        finally:
            os.close(terminal)
        return proc.wait(), shown.decode(errors="replace").replace("\r", "")

    def report(self, good: bool, what: str, detail: str = "") -> None:
        self.failed += not good
        print(f"  {'ok    ' if good else 'FAILED'} {what}", flush=True)
        if detail and not good:
            print("         " + detail.strip()[-1500:].replace("\n", "\n         "), flush=True)

    def routing(self) -> None:
        print("\n1. The router chooses")
        for prompt, target in PROMPTS.items():
            done = self.ask("--json", prompt)
            try:
                got = json.loads(done.stdout)
            except ValueError:
                self.report(False, f"{prompt!r}", done.stderr)
                continue
            good = got["routed"] == target and bool(got["answers"])
            self.report(good, f"{prompt!r} -> {got['routed']}, {got['route_ms']} ms", f"expected {target}; {got['reason']}")

    def answer(self) -> None:
        print("\n2. The local model answers")
        started = time.monotonic()
        done = self.ask("-p", "--to", "local", "what does HTTP 409 mean")
        text = done.stdout.strip()
        self.report(done.returncode == 0 and "conflict" in text.lower(),
                    f"{len(text)} characters in {time.monotonic() - started:.0f} s: {text[:70]!r}", done.stderr or text)

    def approval(self, local: bool) -> None:
        print("\n3. Asks before a cloud model gets a prompt that may be sensitive")
        code, shown = self.in_terminal("", "--to", "opus", SENSITIVE)
        self.report("may be sensitive" in shown, "it asks", shown)
        self.report(code == 2 and "nothing was sent" in shown and not self.launched.exists(), "Enter sends nothing", shown)
        if local:
            code, shown = self.in_terminal("l", "--to", "opus", SENSITIVE)
            self.report(code == 0 and "kept local" in shown and not self.launched.exists(), "l keeps it local and answers", shown)
        code, shown = self.in_terminal("o", "--to", "opus", SENSITIVE)
        self.report(code == 0 and self.launched.exists(), "o opens Claude Code (a stand-in here)", shown)
        log = self.folder / "trivium_log"
        self.report(log.exists() and "jan@example.com" not in log.read_text(encoding="utf-8"), "the log does not keep the address")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(server: subprocess.Popen, port: int, seconds: int) -> bool:
    for _ in range(seconds):
        if server.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1):
                return True
        except OSError:
            time.sleep(1)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--runtime", default="mlx", choices=["mlx", "torch", "llamacpp"])
    args = parser.parse_args()
    system = f"macOS {platform.mac_ver()[0]}" if sys.platform == "darwin" else platform.system()
    print(f"{system}, {platform.machine()}, Python {platform.python_version()}, runtime {args.runtime}")
    with tempfile.TemporaryDirectory() as tmp:
        t = Try(Path(tmp), free_port(), args.runtime)
        print("Loading the model (the first time it is downloaded, which can take long) ...", flush=True)
        output = Path(tmp) / "serve.txt"
        with open(output, "w") as f:
            server = subprocess.Popen([*ASK, "serve"], cwd=ROOT, env=t.env("plain"), stdout=f, stderr=f)
        try:
            up = wait_for(server, t.port, 3600)
            t.report(up, "`ask serve` runs", output.read_text(errors="replace"))
            if up:
                t.routing()
                if args.runtime != "llamacpp":
                    t.answer()
                t.approval(local=args.runtime != "llamacpp")
        finally:
            server.terminate()
            server.wait()
    print(f"\n{'Everything works.' if not t.failed else f'{t.failed} failed.'}")
    return 1 if t.failed else 0


if __name__ == "__main__":
    sys.exit(main())
