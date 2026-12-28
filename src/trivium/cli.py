"""ask: route a prompt to local Qwen, Claude Code or Codex.

  trivium                            the terminal app: type prompts, pick, run and rate in one place

  ask "fix the flaky auth test"      route, then open an interactive session
  ask -p "what does EPERM mean"      one-shot: print the answer and exit
  ask --ask "..."                    show the likeliest targets and let me pick
  ask --to opus "..."                skip the router (still logged as a label)
  ask --via codex "..."              route, then use the Codex model of the same tier
  ask why "..."                      show the decision without running anything
  ask why --json "..."               the decision as JSON, for scripts and editors
  ask serve                          keep the router model warm (recommended)
  ask service install|uninstall|status   run `ask serve` at login (launchd, or a Windows task)
  ask rate good|bad [--should T]     label the last decision
  ask eval evals/prompts.jsonl       measure router accuracy on labelled prompts
  ask calibrate evals/prompts.jsonl  fit per-question temperatures from labelled prompts
  ask correct evals/prompts.jsonl    fit a correction model on the router's scores
  ask export --out mine.jsonl        turn the decision log into labelled prompts to review
  ask judge evals/sensitivity-120.jsonl   can the router's model tell that a prompt is private?
  ask clean [--write]                redact old prompts in the decision log as the guard would today
  ask targets                        list targets and the config in use
  ask token                          the API token for connecting another dashboard
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import config, guard, judge, launch, log, policy, server, state
from .server import Remote

BACKENDS = config.BACKENDS


def backend_name(cfg: dict, name: str | None = None) -> str:
    return name or cfg["router"].get("backend", "semif")


def load_engine(cfg: dict, name: str):
    if name == "laya":
        from .laya_engine import LayaEngine

        return LayaEngine(cfg["router"])
    if name == "systemone":
        from .systemone_engine import SystemOneEngine

        return SystemOneEngine(cfg["router"])
    from .engine import Engine

    return Engine(cfg["router"])


def connect(cfg: dict, name: str | None = None) -> Remote | None:
    """The router on another machine (router.url), or None when it is not set or cannot be used. The config in
    memory then describes that router, so what depends on it (the correction model, whether the local model
    can answer) is right. Sends no prompt."""
    url = cfg["router"].get("url")
    if not url:
        return None
    name = backend_name(cfg, name)
    remote = Remote(cfg["router"]["port"], url)
    if not remote.alive():
        why = remote.why
    elif remote.backend != name:
        why = f"it uses the {remote.backend} router, not {name}"
    elif remote.router.get("runtime", "mlx") not in config.RUNTIMES:
        why = "it does not say which router it is"
    else:
        cfg["router"].update({k: remote.router.get(k) for k in config.ROUTER_IDENTITY if k in remote.router})
        return remote
    print(f"trivium: not using the router at {url}: {why}; trying this machine", file=sys.stderr)
    return None


class NoRouter:
    """In place of a router when neither the other machine nor this one has one: every prompt goes to the
    fallback target."""

    metadata, load_seconds = {"source": "none"}, 0.0

    def __init__(self, error: Exception):
        self.error = error

    def route(self, state: dict, questions: dict):
        raise RuntimeError(f"no router on this machine either: {self.error}")

    def generate(self, prompt: str, max_tokens: int = 2048):
        raise RuntimeError(f"no local model on this machine: {self.error}")


def backend(cfg: dict, name: str | None = None):
    """The router on another machine if there is one, else the one on this machine."""
    return connect(cfg, name) or own_backend(cfg, name)


def own_backend(cfg: dict, name: str | None = None):
    """The warm server if it is up and runs the backend asked for, else load in-process."""
    name = backend_name(cfg, name)
    remote = Remote(cfg["router"]["port"])
    if remote.alive():
        if remote.backend == name:
            return remote
        # Never apply one backend's calibration to another backend's scores.
        print(f"trivium: the running server uses the {remote.backend} router, not {name}; "
              f"loading {name} in-process (restart `ask serve` to switch it)", file=sys.stderr)
    else:
        print(f"trivium: loading the {name} router in-process (run `ask serve` to keep it warm)", file=sys.stderr)
    try:
        return load_engine(cfg, name)
    except (ImportError, OSError, RuntimeError) as error:
        if not cfg["router"].get("url"):
            raise
        return NoRouter(error)  # a machine that leans on another one need not have a model


def raw_route(cfg: dict, engine, prompt: str, repo: str | None, cache_as: str | None = None,
              questions: dict | None = None) -> tuple[dict, float]:
    """The router's scores. With cache_as (a backend name), scores are kept on disk and reused for the
    same evidence, questions and router settings; rules, calibration and weights still apply afterwards."""
    evidence = state.build(prompt, repo, cfg["router"]["max_prompt_chars"])
    questions = questions or cfg["questions"]
    started = time.perf_counter()
    cached = None
    if cache_as:
        import hashlib

        key = json.dumps([evidence, questions, cfg["router"], cache_as], sort_keys=True)
        # shortcut: one small file per distinct prompt and never removed, add eviction if the folder grows large
        cached = log.LOG.parent / "route-cache" / (hashlib.sha256(key.encode()).hexdigest() + ".json")
        try:
            return json.loads(cached.read_text()), time.perf_counter() - started
        except (OSError, ValueError):
            pass  # not cached yet, or a file cut short: ask the router
    probs, _ = engine.route(evidence, questions)
    if cached:
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(probs))
    return probs, time.perf_counter() - started


def route(cfg: dict, engine, prompt: str, repo: str | None, name: str) -> tuple[policy.Decision, float]:
    started = time.perf_counter()
    try:
        probs, elapsed = raw_route(cfg, engine, prompt, repo, name if cfg["router"].get("cache") else None,
                                   judge.questions(cfg))
    except (RuntimeError, OSError) as error:
        # A router that is down must not block the prompt: send it to the fallback and say why.
        print(f"trivium: the router failed ({error}); using the fallback {cfg['fallback']}", file=sys.stderr)
        return policy.Decision(cfg["fallback"], f"router failed: {error}"), time.perf_counter() - started
    private = probs.pop(judge.KEY, None)  # no part of the routing, nor of what is logged about it
    decision = policy.decide(cfg, answers_for(cfg, name, probs))
    decision.scores = probs
    decision.private = private["private"] if private else None
    return decision, elapsed


def answers_for(cfg: dict, name: str, probs: dict) -> dict:
    """Router scores -> answers. The correction model, when on, replaces option weights and
    temperatures: it is fitted on the raw scores and learns both."""
    if model := config.correction(cfg, name):
        from . import correct

        return policy.summarize(correct.apply(model, probs))
    return policy.summarize(probs, config.temperatures(cfg, name), config.option_weights(cfg))


def describe(cfg: dict, decision: policy.Decision, elapsed: float | None, verbose: bool) -> str:
    target = cfg["targets"][decision.target]
    labels = "/".join(a["choice"] for a in decision.answers.values())
    timing = f" · {elapsed * 1000:.0f} ms" if elapsed is not None else ""
    line = f"→ {decision.target} ({target['model']}) · {labels or 'manual'}{timing} · {decision.reason}"
    if verbose:
        for qid, a in decision.answers.items():
            ranked = sorted(a["probabilities"].items(), key=lambda kv: -kv[1])
            line += f"\n  {qid:<11}" + "  ".join(f"{o}={p:.2f}" for o, p in ranked)
    return line


class Terminal:
    """The terminal itself, also when stdin or stdout is a pipe. Two files, because Python cannot open one
    terminal for reading and writing at once: open("/dev/tty", "r+") fails with "not seekable"."""

    def __init__(self, reader: str, writer: str):
        self.reader = open(reader)
        self.writer = open(writer, "w")
        self.fileno, self.isatty, self.readline = self.reader.fileno, self.reader.isatty, self.reader.readline
        self.write, self.flush = self.writer.write, self.writer.flush


def open_tty() -> Terminal | None:
    """None when there is no terminal (a script or a service)."""
    try:
        return Terminal("CONIN$", "CONOUT$") if os.name == "nt" else Terminal("/dev/tty", "/dev/tty")
    except OSError:
        return None


def pick(cfg: dict, decision: policy.Decision, tty=None) -> str | None:
    """Show the likeliest targets and read a choice from the terminal. None keeps the decision."""
    options = policy.alternatives(cfg, decision.answers)[:3]
    tty = tty or open_tty()
    if tty is None:
        return None  # keep the router's decision
    tty.write("trivium: pick a target\n")
    for i, (name, p) in enumerate(options, 1):
        tty.write(f"  {i}) {name:<16} {cfg['targets'][name]['model']:<20} {p:5.0%}\n")
    tty.write(f"  Enter keeps {decision.target}: ")
    tty.flush()
    answer = tty.readline().strip()
    if answer.isdigit() and 1 <= int(answer) <= len(options):
        return options[int(answer) - 1][0]
    return None


def read_answer(tty, seconds: float) -> str:
    """One line from the terminal, or "" when none came in time."""
    if os.name != "nt":
        import select

        return tty.readline() if select.select([tty], [], [], seconds)[0] else ""
    import threading

    got: list[str] = []
    reader = threading.Thread(target=lambda: got.append(tty.readline()), daemon=True)
    reader.start()
    reader.join(seconds)
    return got[0] if got else ""


def approve(cfg: dict, guarded: list[dict], target: dict, tty=None) -> str:
    """Ask on the terminal whether a cloud model may get this prompt: "local", "redact", "once" or "cancel".
    No terminal, no answer in time or anything else than one of the keys is "cancel"."""
    tty = tty or open_tty()
    if tty is None:
        return "cancel"
    keys = {"r": ("redact", "redact it and send"), "o": ("once", "send it as it is, once")}
    keys = {k: v for k, v in keys.items() if v[0] in guard.choices(guarded, target)}
    if guard.can_stay_local(cfg):
        keys = {"l": ("local", "keep it local"), **keys}
    if os.name != "nt" and tty.isatty():
        import termios

        termios.tcflush(tty, termios.TCIFLUSH)  # what was typed or pasted before the question is no answer
    tty.write(f"trivium: may be sensitive: {guard.describe(guard.pending(guarded, target), verb=False)}\n"
              f"  destination: {target['model']} ({guard.where(target)})\n  "
              + "   ".join(f"{k}) {text}" for k, (_, text) in keys.items()) + "   Enter) send nothing: ")
    tty.flush()
    answer = read_answer(tty, (cfg.get("sensitivity") or {}).get("confirm_timeout", 60)).strip().lower()
    if not answer:
        tty.write("\n")
    return keys[answer][0] if answer in keys else "cancel"


def keep_where(cfg: dict, args, guarded: list[dict]) -> str | None:
    """guard.local_target, and a refusal when the flags ask for something else than what it says."""
    only = guard.local_target(cfg, guarded)
    if only and (args.no_local or args.via):
        guard.check_local(guarded, {"vendor": args.via or "a cloud model"})
    if only and args.to:
        guard.check_local(guarded, cfg["targets"][policy.resolve_to(cfg, args.to)])
    return only


def run(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ask", description="Route a prompt to the right model.")
    parser.add_argument("prompt", nargs="*")
    parser.add_argument("-p", "--print", dest="one_shot", action="store_true", help="one-shot, non-interactive")
    parser.add_argument("--ask", action="store_true", help="show the likeliest targets and let me pick")
    parser.add_argument("--to", help="skip routing: target name, short name (opus, sol) or model id")
    parser.add_argument("--via", choices=["claude", "codex"], help="keep the routed tier, use this vendor")
    parser.add_argument("--no-local", action="store_true", help="never answer with the local model")
    parser.add_argument("--dry", action="store_true", help="decide and print, but do not run")
    parser.add_argument("--json", action="store_true", help="print the decision as JSON on stdout, do not run")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    args.dry = args.dry or args.json

    prompt = " ".join(args.prompt).strip()
    if not prompt and not sys.stdin.isatty():
        prompt = sys.stdin.read().strip()
    if not prompt:
        parser.error("no prompt given")

    cfg = config.load()
    remote = connect(cfg)  # first, because it decides whether a local model can answer; sends no prompt
    # Before anything else: what the guard removes must not reach the router, the log or a model.
    try:
        prompt, guarded = guard.apply(cfg, prompt, os.getcwd())
        # Before a model is loaded or a System One server is called.
        only = keep_where(cfg, args, guarded)
    except guard.Blocked as error:
        print(f"trivium: blocked: {error}", file=sys.stderr)
        return 2
    if guarded:
        print(f"trivium: guard {guard.describe(guarded)}", file=sys.stderr)
    name = backend_name(cfg)
    cwd = os.getcwd()
    repo = state.repo_name(cwd)
    engine, elapsed, picked = remote, None, None

    if args.to:
        decision = policy.Decision(policy.resolve_to(cfg, args.to), "manual --to")
    else:
        engine = remote or (own_backend(cfg) if cfg["router"].get("url") else backend(cfg))
        decision, elapsed = route(cfg, engine, guard.for_router(cfg, prompt), repo, name)
    if judge.enabled(cfg):
        # Also with --to and --via: a way around the router is no way around the guard.
        if args.to and engine is None:
            try:
                engine = backend(cfg)
            except (ImportError, OSError, RuntimeError) as error:
                print(f"trivium: no router to judge the prompt with ({error})", file=sys.stderr)
        failed = not args.to and not decision.answers
        if found := judge.look(cfg, None if failed else engine, prompt, repo, decision.private):
            guarded = [*guarded, found]
            print(f"trivium: guard {guard.describe([found])}", file=sys.stderr)
            try:
                only = keep_where(cfg, args, guarded)
            except guard.Blocked as error:
                print(f"trivium: blocked: {error}", file=sys.stderr)
                return 2
    if not args.to:
        if only and not decision.answers:
            print("trivium: blocked: the router failed and the prompt must stay local; nothing was sent",
                  file=sys.stderr)
            return 2
    routed = decision.target
    try:
        if only and not args.to:
            only = launch.keep_local(cfg, decision, only, guard.describe(guard.local_only(guarded), verb=False))
        elif only:
            only, down = launch.reachable(cfg, decision.target, stay=True)
            if down:
                decision.target, decision.reason = only, f"{decision.reason}; {down}"
    except guard.LocalOnly as error:
        print(f"trivium: blocked: {error}", file=sys.stderr)
        return 2
    ask_now = not only and (args.ask or (decision.unsure and cfg["router"].get("ask_when_unsure", False)))
    if ask_now and decision.answers and not args.dry:
        print(describe(cfg, decision, elapsed, True), file=sys.stderr)
        picked = pick(cfg, decision)
        if picked:
            decision.target, decision.reason = picked, "picked with --ask"
    if args.via:
        decision.target = policy.via(cfg, decision.target, args.via)
    if args.no_local and guard.is_local(cfg["targets"][decision.target]):
        decision.target = policy.via(cfg, decision.target, "claude")
    if not only:
        decision.target, down = launch.reachable(cfg, decision.target)
        if down:
            decision.reason += f"; {down}"
    # Laya and the llama.cpp runtime only decide, so there is nothing local to answer with.
    no_local = args.no_local or not config.answers_locally(cfg)
    if no_local and cfg["targets"][decision.target]["vendor"] == "local":
        decision.target = policy.via(cfg, decision.target, "claude")

    waiting = guard.pending(guarded, cfg["targets"][decision.target])
    choice = None
    if waiting and not args.dry:
        choice = approve(cfg, guarded, cfg["targets"][decision.target])
        if choice == "local":
            try:
                only = launch.keep_local(cfg, decision, guard.local_name(cfg), "you chose so")
            except guard.LocalOnly as error:
                print(f"trivium: blocked: {error}", file=sys.stderr)
                return 2
        elif choice != "cancel":
            prompt, guarded = guard.settle(cfg, prompt, guarded, choice, cfg["targets"][decision.target])

    if args.json:
        target = cfg["targets"][decision.target]
        print(json.dumps({
            "target": decision.target, "vendor": target["vendor"], "model": target["model"],
            "effort": target.get("effort"), "reason": decision.reason, "unsure": decision.unsure,
            "routed": routed, "backend": name, "route_ms": elapsed and round(elapsed * 1000, 1),
            "guard": guarded, "kept_local": bool(only), "needs_approval": bool(waiting),
            "answers": decision.answers,
            "alternatives": [(only, 1.0)] if only else policy.alternatives(cfg, decision.answers) if decision.answers else [],
            "command": None if target["vendor"] == "local" or waiting else launch.argv(
                target, prompt, one_shot=args.one_shot, guarded=guarded),
        }, indent=2))
    else:
        print(describe(cfg, decision, elapsed, args.verbose or args.dry), file=sys.stderr)
        if waiting and args.dry:
            print("  needs your approval before it is sent", file=sys.stderr)
    log.append({
        "type": "decision", "prompt": guard.for_log(cfg, prompt, guarded), "cwd": cwd, "repo": repo, "backend": name,
        "answers": decision.answers, "scores": decision.scores, "routed": routed,
        "target": decision.target, "reason": decision.reason, "via": args.via, "manual": bool(args.to or picked),
        "one_shot": args.one_shot, "route_ms": elapsed and round(elapsed * 1000, 1), "guard": guarded,
        "kept_local": bool(only), **({"approval": choice} if choice else {}),
    })
    if args.dry:
        return 0
    if choice == "cancel":
        print("trivium: not approved; nothing was sent", file=sys.stderr)
        return 2

    target = cfg["targets"][decision.target]
    if target["vendor"] == "local" or args.one_shot or launch.direct(target, decision.answers):
        # One-shot answers stream through the CLIs' JSON events, so a model that thinks for a while
        # shows what it is doing instead of printing nothing until it is done.
        from . import repl, session

        router = session.Router(cfg=cfg, engine=engine)
        got = repl.print_events(router.one_shot(decision.target, prompt, cwd, guarded, decision.answers))
        return 0 if got else 1
    cmd = launch.argv(target, prompt, one_shot=False, guarded=guarded)
    try:
        if os.name == "nt":  # execvp does not replace the process on Windows; run it and wait
            import subprocess

            return subprocess.run(launch.resolve(cmd)).returncode
        os.execvp(cmd[0], cmd)
    except FileNotFoundError:
        print(f"trivium: `{cmd[0]}` is not on PATH", file=sys.stderr)
        return 127


def cmd_serve(argv: list[str]) -> int:
    from .server import serve

    cfg = config.load()
    name = backend_name(cfg)
    port = cfg["router"]["port"]
    # Check the port before spending seconds on loading a model that could not be served.
    running = Remote(port)
    if running.alive():
        print(f"trivium: a server is already running on port {port} "
              f"(backend {running.backend}, {running.metadata['source']}).\n"
              f"  Stop it first: `ask service uninstall` if it runs as a service, otherwise "
              f"`kill $(lsof -tiTCP:{port} -sTCP:LISTEN)` (Windows: end its `ask.exe` in Task Manager).",
              file=sys.stderr)
        return 1
    if not server.port_free(port):
        print(f"trivium: port {port} is in use by another program; set router.port to a free port.",
              file=sys.stderr)
        return 1
    engine = connect(cfg)
    if engine:
        serve(engine, port, name, cfg)
        return 0
    engine = load_engine(cfg, name)
    # Warm up: the first call at a new shape compiles kernels.
    engine.route(state.build("warm up", None, 100), cfg["questions"])
    serve(engine, port, name, cfg)
    return 0


def cmd_service(argv: list[str]) -> int:
    from . import service

    parser = argparse.ArgumentParser(prog="ask service")
    parser.add_argument("action", choices=["install", "uninstall", "status"])
    action = parser.parse_args(argv).action
    return {"install": service.install, "uninstall": service.uninstall, "status": service.status}[action]()


def cmd_rate(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ask rate")
    parser.add_argument("verdict", choices=["good", "bad"])
    parser.add_argument("--should", help="the target it should have gone to")
    parser.add_argument("--note")
    args = parser.parse_args(argv)
    last = log.last_decision()
    if not last:
        print("trivium: nothing to rate yet", file=sys.stderr)
        return 1
    should = policy.resolve_to(config.load(), args.should) if args.should else None
    log.append({"type": "feedback", "decision": last["id"], "verdict": args.verdict,
                "should": should, "note": args.note})
    print(f"trivium: rated {last['target']} as {args.verdict}" + (f", should be {should}" if should else ""),
          file=sys.stderr)
    return 0


def _labelled(path: str, split: str | None = None) -> list[dict]:
    """Labelled prompts; with split, only rows whose "split" field matches (e.g. train or test)."""
    rows = [json.loads(line) for line in open(path) if line.strip()]
    if split:
        rows = [r for r in rows if r.get("split") == split]
        if not rows:
            raise SystemExit(f"trivium: no rows with split={split!r} in {path}")
    return rows


def cmd_eval(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ask eval")
    parser.add_argument("file")
    parser.add_argument("--show-misses", action="store_true")
    parser.add_argument("--sweep", action="store_true",
                        help="also show right target and fallback rate for a range of confidence floors")
    parser.add_argument("--backend", choices=BACKENDS, help="router to evaluate (default: config)")
    parser.add_argument("--split", help="only rows with this split field, e.g. test")
    args = parser.parse_args(argv)
    cfg = config.load()
    name = backend_name(cfg, args.backend)
    engine = backend(cfg, name)
    rows = _labelled(args.file, args.split)
    temps = config.temperatures(cfg, name)
    scored = []  # route every prompt once; thresholds are applied afterwards
    for row in rows:
        probs, elapsed = raw_route(cfg, engine, row["prompt"], row.get("repo"))
        expected = policy.decide(cfg, {q: {"choice": c, "p": 1.0} for q, c in row["expect"].items()}).target
        scored.append((row, answers_for(cfg, name, probs), expected, elapsed))
    hits = {q: 0 for q in cfg["questions"]}
    targets_hit, unsure, misses = 0, 0, []
    for row, answers, expected, _ in scored:
        decision = policy.decide(cfg, answers)
        unsure += bool(decision.unsure)
        targets_hit += decision.target == expected
        wrong = {}
        for q, want in row["expect"].items():
            got = answers[q]["choice"]
            hits[q] += got == want
            if got != want:
                wrong[q] = f"{got}@{answers[q]['p']:.2f} (want {want})"
        if wrong or decision.target != expected:
            misses.append((row["prompt"], decision.target, expected, wrong))
    n = len(rows)
    times = sorted(t for *_, t in scored)
    print(f"{n} prompts{f' ({args.split})' if args.split else ''} · router {engine.metadata['source']}"
          + (" · corrected" if config.correction(cfg, name) else " · calibrated" if temps else ""))
    for q, h in hits.items():
        print(f"  {q:<11} {h / n:6.1%}")
    print(f"  {'target':<11} {targets_hit / n:6.1%}   (same target as the labels would route to)")
    print(f"  {'unsure':<11} {unsure / n:6.1%}   (sent to fallback {cfg['fallback']})")
    print(f"  latency     p50 {times[n // 2] * 1000:.0f} ms · p90 {times[int(n * 0.9)] * 1000:.0f} ms")
    if args.sweep:
        print(f"\n  one floor for every question (your config: {cfg.get('min_confidence', {})})")
        print(f"  {'floor':>5}  {'right target':>12}  {'fallback':>8}  {'right when routed':>17}")
        for floor, right, fell, precise in sweep(cfg, scored):
            print(f"  {floor:5.2f}  {right:12.1%}  {fell:8.1%}  {precise:17.1%}")
    if args.show_misses:
        for prompt, got, want, wrong in misses:
            print(f"\n- {prompt[:90]!r}\n  routed {got}, labels say {want}  {wrong or ''}")
    return 0


FLOORS = [0.0, 0.3, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7, 0.8, 0.9]


def sweep(cfg: dict, scored: list) -> list[tuple[float, float, float, float]]:
    """(floor, right target, fallback rate, right target among prompts that were not sent to fallback)."""
    out = []
    for floor in FLOORS:
        at_floor = {**cfg, "min_confidence": {q: floor for q in cfg["questions"]}}
        right = fell = routed_right = 0
        for _, answers, expected, _ in scored:
            decision = policy.decide(at_floor, answers)
            right += decision.target == expected
            if decision.unsure:
                fell += 1
            else:
                routed_right += decision.target == expected
        n = len(scored)
        out.append((floor, right / n, fell / n, routed_right / (n - fell) if n > fell else 0.0))
    return out


def cmd_calibrate(argv: list[str]) -> int:
    from . import calibrate

    parser = argparse.ArgumentParser(prog="ask calibrate")
    parser.add_argument("file", help="labelled prompts, same format as ask eval")
    parser.add_argument("--backend", choices=BACKENDS, help="router to calibrate (default: config)")
    parser.add_argument("--write", action="store_true",
                        help=f"save the temperatures to {config.calibration_path()} instead of printing a block")
    parser.add_argument("--split", help="only rows with this split field, e.g. train")
    args = parser.parse_args(argv)
    cfg = config.load()
    name = backend_name(cfg, args.backend)
    engine = backend(cfg, name)
    rows = _labelled(args.file, args.split)
    samples: dict[str, list] = {q: [] for q in cfg["questions"]}
    for row in rows:
        probs, _ = raw_route(cfg, engine, row["prompt"], row.get("repo"))
        for q, truth in row["expect"].items():
            samples[q].append((probs[q], truth))
    print(f"{len(rows)} prompts · router {engine.metadata['source']}")
    print(f"  {'question':<11} {'T':>6}  {'NLL before':>10} {'after':>6}  {'ECE before':>10} {'after':>6}")
    fitted = {}
    for q, s in samples.items():
        t = calibrate.fit(s)
        fitted[q] = t
        edge = "  (at the grid edge: needs more labelled data)" if calibrate.at_edge(t) else ""
        print(f"  {q:<11} {t:6.2f}  {calibrate.nll(s, 1.0):10.3f} {calibrate.nll(s, t):6.3f}"
              f"  {calibrate.ece(s, 1.0):10.3f} {calibrate.ece(s, t):6.3f}{edge}")
    if args.write:
        path = config.write_calibration(name, fitted)
        print(f"\nSaved to {path}; it overrides calibration.{name} in {config.config_path()}.")
        print("Re-check your min_confidence values with `ask eval --sweep`: they are read on the new scale.")
    else:
        print(f"\nAdd to your targets.yaml ({config.config_path()}), or re-run with --write:\n\ncalibration:\n  {name}:")
        for q, t in fitted.items():
            print(f"    {q}: {t}")
    if len(rows) < 200:
        print(f"\nOnly {len(rows)} labelled prompts: treat these temperatures as a rough start, "
              "and re-fit once you have a few hundred.", file=sys.stderr)
    return 0


def cmd_correct(argv: list[str]) -> int:
    from . import correct

    parser = argparse.ArgumentParser(
        prog="ask correct",
        description="Fit a correction model on the router's scores. Rows with split \"test\" are never "
                    "fitted on; they show what the model changes.")
    parser.add_argument("files", nargs="+", help="labelled prompts; rows that carry \"probs\" (ask export, "
                                                 "evals/scores) are not routed again")
    parser.add_argument("--backend", choices=BACKENDS, help="router to correct (default: config)")
    parser.add_argument("--write", action="store_true", help=f"save the model to {config.correction_path()}")
    args = parser.parse_args(argv)
    cfg = config.load()
    name = backend_name(cfg, args.backend)
    rows = [row for f in args.files for row in _labelled(f)]
    engine = None
    for row in rows:
        if "probs" not in row:
            engine = engine or backend(cfg, name)
            row["probs"], _ = raw_route(cfg, engine, row["prompt"], row.get("repo"))
    train = [r for r in rows if r.get("split") != "test"]
    held = [r for r in rows if r.get("split") == "test"]
    if not train:
        raise SystemExit("trivium: every row has split \"test\"; nothing to fit on")
    model = correct.fit([(r["probs"], r["expect"]) for r in train], cfg["questions"])
    print(f"fitted on {len(train)} prompts · router {name}")
    if held:
        def right(answers_of):
            hits = {q: 0 for q in cfg["questions"]}
            target = 0
            for r in held:
                answers = answers_of(r["probs"])
                for q, want in r["expect"].items():
                    hits[q] += answers[q]["choice"] == want
                wanted = policy.decide(cfg, {q: {"choice": c, "p": 1.0} for q, c in r["expect"].items()}).target
                target += policy.decide({**cfg, "min_confidence": {}}, answers).target == wanted
            return {**hits, "target": target}

        before = right(lambda p: policy.summarize(p, config.temperatures(cfg, name), config.option_weights(cfg)))
        after = right(lambda p: policy.summarize(correct.apply(model, p)))
        print(f"  on the {len(held)} prompts with split \"test\" (not fitted on):")
        print(f"  {'':<11} {'router':>7} {'corrected':>10}")
        for key in before:
            print(f"  {key:<11} {before[key] / len(held):7.1%} {after[key] / len(held):10.1%}")
    else:
        print("  no rows with split \"test\": nothing to check the model on")
    if args.write:
        path = config.write_correction(name, model)
        print(f"\nSaved to {path}. Turn it on with router.correction: true in {config.config_path()}.")
    else:
        print("\nNot saved; re-run with --write to keep it.")
    if len(train) < 200:
        print(f"\nOnly {len(train)} labelled prompts: a model fitted on so few can do more harm than good.",
              file=sys.stderr)
    return 0


def cmd_export(argv: list[str]) -> int:
    from . import export

    parser = argparse.ArgumentParser(prog="ask export", description="Decision log -> labelled prompts.")
    parser.add_argument("--out", required=True, help="JSONL file for ask eval / ask calibrate")
    parser.add_argument("--only-rated", action="store_true", help="only decisions rated or picked with --ask")
    parser.add_argument("--since", help="only decisions on or after this day (YYYY-MM-DD, UTC)")
    args = parser.parse_args(argv)
    cfg = config.load()
    if not log.LOG.exists():
        print(f"trivium: no decision log at {log.LOG}", file=sys.stderr)
        return 1
    records = [json.loads(line) for line in log.LOG.read_text().splitlines() if line.strip()]
    since = export.since_timestamp(args.since) if args.since else None
    rows, skipped = export.rows_from_log(records, cfg, args.only_rated, since)
    export.write(rows, args.out)
    review = sum(r["needs_review"] for r in rows)
    kinds = {k: sum(r["label"] == k for r in rows) for k in ("confirmed-target", "inferred-from-feedback", "router")}
    print(f"trivium: wrote {len(rows)} prompts to {args.out} ({review} need review)", file=sys.stderr)
    print("  labels: " + ", ".join(f"{k} {v}" for k, v in kinds.items()), file=sys.stderr)
    if any(skipped.values()):
        print("  skipped: " + ", ".join(f"{k} {v}" for k, v in skipped.items() if v), file=sys.stderr)
    print("  check the rows with needs_review before using the file for ask eval or ask calibrate",
          file=sys.stderr)
    return 0


def cmd_clean(argv: list[str]) -> int:
    from . import clean

    parser = argparse.ArgumentParser(
        prog="ask clean", description="Clean the decision log with the guard and sensitivity settings you have now.")
    parser.add_argument("--write", action="store_true", help="change the log; without it, only count")
    args = parser.parse_args(argv)
    cfg = config.load()
    if not log.LOG.exists():
        print(f"trivium: no decision log at {log.LOG}", file=sys.stderr)
        return 1
    try:
        n = clean.clean(cfg, log.LOG, args.write)
    except (OSError, RuntimeError) as error:
        print(f"trivium: the log was not cleaned: {error}", file=sys.stderr)
        return 1
    print(f"{log.LOG}: {n['records']} records\n"
          f"  {n['redacted']} with a placeholder instead of the finding\n"
          f"  {n['emptied']} without the text (a sensitive folder, or refused today)\n"
          f"  {n['unreadable']} unreadable lines removed")
    if not args.write:
        print("Nothing changed yet. `ask clean --write` does it; the old text cannot be brought back.")
    return 0


def cmd_judge(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="ask judge", description="Measure whether the router's model can tell that a prompt is private, and "
                                      "find the threshold for this router. The prompts stay on this machine.")
    parser.add_argument("files", nargs="+", help='JSON lines with "prompt" and "sensitive": true or false')
    parser.add_argument("--write", action="store_true", help=f"keep the threshold in {judge.path()}")
    args = parser.parse_args(argv)
    try:
        rows = judge.read(args.files)
    except (OSError, ValueError) as error:
        raise SystemExit(f"trivium: {error}") from None
    cfg = config.load()
    engine = backend(cfg, "semif")
    for i, r in enumerate(rows, 1):
        r["p"] = judge.ask(cfg, engine, r["prompt"], r["repo"])
        if i % 25 == 0:
            print(f"trivium: {i} of {len(rows)}", file=sys.stderr)
    limit = judge.choose(rows)
    print(f"threshold {limit:.3f}, chosen on the prompts whose split is not \"test\"")
    names = {"private": f"private, caught (at least {judge.CATCH:.0%})",
             "alike": f"ordinary but alike, alarm (at most {judge.ALIKE:.0%})",
             "everyday": f"everyday, alarm (at most {judge.EVERYDAY:.0%})"}
    held = judge.rates(rows, limit, test=True)
    print(f"  {'':<44} {'chosen on':>12} {'test':>12}")
    for group, seen in judge.rates(rows, limit, test=False).items():
        cells = [f"{a} of {b}" for a, b in (seen, held[group])]
        print(f"  {names[group]:<44} {cells[0]:>12} {cells[1]:>12}")
    if held["private"][1] < 30:
        print(f"\nOnly {held['private'][1]} private prompts to check on: take the outcome as a rough indication.")
    if not judge.good_enough(held):
        print("\nNot good enough on the test half, so not saved: this router cannot judge prompts like these.")
        return 1
    if args.write:
        print(f"\nSaved to {judge.write(cfg, limit)}. Turn it on with guard.judged in {config.config_path()}.")
    else:
        print("\nGood enough. Not saved; run it again with --write to keep the threshold.")
    return 0


def cmd_token(argv: list[str]) -> int:
    """Print the API token, for connecting another dashboard or script to `ask serve`."""
    from . import security

    parser = argparse.ArgumentParser(prog="ask token")
    parser.add_argument("--router", action="store_true",
                        help="the token for another machine that uses the router here (TRIVIUM_ROUTER_TOKEN)")
    if parser.parse_args(argv).router:
        print(security.router_token())
        print(f"(stored in {security.router_token_path()}; set it as TRIVIUM_ROUTER_TOKEN on the other machine)", file=sys.stderr)
        return 0
    print(security.token())
    print(f"(stored in {security.token_path()}; send it as {security.TOKEN_HEADER})", file=sys.stderr)
    return 0


def cmd_targets(argv: list[str]) -> int:
    cfg = config.load()
    print(f"config: {config.config_path()} · backend: {backend_name(cfg)} · "
          f"runtime: {cfg['router'].get('runtime', 'mlx')}")
    for name, t in cfg["targets"].items():
        effort = f" effort={t['effort']}" if t.get("effort") else ""
        print(f"  {name:<16} {t['vendor']:<7} {t['tier']:<9} {t['model']}{effort}")
    return 0


COMMANDS = {
    "why": lambda a: run(["--dry", *a]),
    "serve": cmd_serve,
    "service": cmd_service,
    "rate": cmd_rate,
    "eval": cmd_eval,
    "calibrate": cmd_calibrate,
    "correct": cmd_correct,
    "export": cmd_export,
    "clean": cmd_clean,
    "judge": cmd_judge,
    "targets": cmd_targets,
    "token": cmd_token,
}


def main() -> None:
    argv = sys.argv[1:]
    if not argv and sys.stdin.isatty():
        # `trivium` or `ask` on its own opens the terminal app.
        from . import repl

        sys.exit(repl.main())
    if argv and argv[0] in COMMANDS:
        sys.exit(COMMANDS[argv[0]](argv[1:]))
    sys.exit(run(argv))
