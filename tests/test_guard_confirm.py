"""The guard action `confirm`: a cloud model gets the prompt after a person agreed, and only then."""

import io
import json
import os
import threading

import pytest

from trivium import cli, config, export, guard, launch, log, repl, session
from test_apps import Keys, api, router  # noqa: F401  (fixtures)
from test_guard import GITHUB, IBAN
from test_runtime import CFG, CODE, QUICK, FakeEngine

ASK = {**CFG, "guard": {"personal": "confirm"}}
WORK = f"add retry to the refund for {IBAN}"
SOL, OPUS = CFG["targets"]["codex-sol"], CFG["targets"]["claude-opus"]


class Tty(io.StringIO):
    """A terminal with one typed line; what is written to it is kept."""

    def __init__(self, answer):
        super().__init__()
        self.answer = answer


@pytest.fixture
def ask(monkeypatch, tmp_path):
    """Run `ask` with a typed answer (None: no terminal). Returns (exit code, engine, ran commands, log)."""
    monkeypatch.setattr(log, "LOG", tmp_path / "decisions.jsonl")
    monkeypatch.setattr(cli.state, "repo_name", lambda cwd: "demo")

    def go(args, answer, cfg=ASK, engine=None):
        """engine: another one than the usual, or the error that loading it gives."""
        engine, ran = engine or FakeEngine({"409": QUICK, "retry": CODE}), []

        def backend(c, name=None):
            if isinstance(engine, Exception):
                raise engine
            return engine

        tty = None if answer is None else Tty(answer)
        monkeypatch.setattr(cli, "backend", backend)
        monkeypatch.setattr(cli.config, "load", lambda: cfg)
        monkeypatch.setattr(cli, "open_tty", lambda: tty)
        monkeypatch.setattr(cli, "read_answer", lambda t, seconds: t.answer)
        monkeypatch.setattr(cli.os, "execvp", lambda f, cmd: ran.append(cmd))
        code = cli.run(args)
        records = [json.loads(x) for x in log.LOG.read_text().splitlines()] if log.LOG.exists() else []
        return code, ran, records, tty and tty.getvalue()
    return go


posix = pytest.mark.skipif(os.name == "nt", reason="runs through execvp")


@pytest.mark.parametrize("answer", [None, "", "\n", "x\n", "yes\n", "O K\n"])
def test_without_a_clear_yes_nothing_is_sent(ask, answer, capsys):
    code, ran, records, _ = ask([WORK], answer)
    assert code == 2 and ran == [] and "nothing was sent" in capsys.readouterr().err
    assert records[-1]["approval"] == "cancel" and IBAN not in json.dumps(records)


@posix
def test_once_and_redact(ask):
    _, ran, records, shown = ask([WORK], "o\n")
    assert ran[0][-1] == WORK and records[-1]["approval"] == "once"
    assert IBAN not in json.dumps(records) + shown and "1 iban" in shown and "gpt-6-sol (codex, cloud)" in shown
    _, ran, _, _ = ask([WORK], "R\n")
    assert ran[0][-1] == "add retry to the refund for [REDACTED:iban]"


def test_keep_local(ask, capsys):
    code, ran, records, _ = ask([WORK], "l\n")
    assert code == 0 and ran == [] and "local answer" in capsys.readouterr().out
    assert records[-1]["target"] == "local" and records[-1]["routed"] == "codex-sol" and records[-1]["kept_local"]


@pytest.mark.parametrize("flags", [["--to", "opus"], ["--via", "claude"], ["--no-local"], ["-p"]])
def test_every_way_to_a_cloud_model_asks(ask, flags):
    assert ask([*flags, WORK], "")[0] == 2


def test_a_local_target_does_not_ask(ask, capsys):
    code, _, records, shown = ask([f"what does 409 mean for {IBAN}"], "x\n")
    assert code == 0 and shown == "" and "approval" not in records[-1]
    assert IBAN not in json.dumps(records)


def test_dry_and_json_do_not_ask_and_give_no_command(ask, capsys):
    code, _, _, shown = ask(["--json", WORK], "o\n")
    body = json.loads(capsys.readouterr().out)
    assert code == 0 and shown == "" and body["needs_approval"] is True and body["command"] is None
    ask(["--dry", WORK], "o\n")
    assert "needs your approval" in capsys.readouterr().err


def test_a_secret_is_never_sent_as_it_is(ask):
    cfg = {**CFG, "guard": {"secrets": "confirm", "personal": "confirm"}}
    code, ran, _, shown = ask([f"add retry with {GITHUB}"], "o\n", cfg)
    assert code == 2 and ran == [] and "o)" not in shown
    prompt, report = guard.apply(cfg, f"{GITHUB} {IBAN}")
    with pytest.raises(ValueError, match="choice"):
        guard.settle(cfg, prompt, report, "once", SOL)
    assert guard.settle(cfg, prompt, report, "redact", SOL)[0] == "[REDACTED:github-token] [REDACTED:iban]"


def test_keep_local_is_not_offered_when_it_cannot(ask):
    cfg = {**ASK, "router": {**CFG["router"], "runtime": "llamacpp"}}
    code, _, _, shown = ask([WORK], "l\n", cfg)
    assert code == 2 and "l)" not in shown


def test_approval_is_for_one_target():
    prompt, report = guard.apply(ASK, WORK)
    _, agreed = guard.settle(ASK, prompt, report, "once", SOL)
    assert launch.argv(SOL, prompt, one_shot=True, guarded=agreed)
    for target, given in ((OPUS, agreed), (SOL, report), (SOL, guard.withdraw(agreed))):
        with pytest.raises(guard.NeedsApproval):
            launch.argv(target, prompt, one_shot=True, guarded=given)


def test_local_and_block_are_stricter():
    cfg = {**CFG, "guard": {"personal": "confirm", "contact": "local"}}
    _, report = guard.apply(cfg, f"{IBAN} a@example.com")
    assert guard.local_target(cfg, report) == "local"


def test_a_system_one_server_does_not_get_the_finding(monkeypatch, tmp_path):
    monkeypatch.setattr(log, "LOG", tmp_path / "decisions.jsonl")
    seen = []
    engine = FakeEngine({"retry": CODE})
    route = engine.route
    engine.route = lambda state, questions: seen.append(json.dumps(state)) or route(state, questions)
    cfg = {**ASK, "router": {**CFG["router"], "backend": "systemone"}}
    session.Router(cfg=cfg, engine=engine).decide(WORK, str(tmp_path))
    assert seen and IBAN not in seen[0] and "REDACTED" in seen[0]


@pytest.mark.skipif(os.name == "nt", reason="needs a pseudo-terminal")
def test_a_real_terminal_ignores_what_was_typed_before_and_times_out():
    import pty
    import time

    prompt, report = guard.apply(ASK, WORK)
    cfg = {**ASK, "sensitivity": {"confirm_timeout": 0.3}}
    for typed, expected in ((None, "cancel"), (b"r\n", "redact")):
        main, side = pty.openpty()
        os.write(main, b"o\n")  # pasted along with the prompt
        time.sleep(0.05)
        if typed:
            threading.Timer(0.1, os.write, (main, typed)).start()
        assert cli.approve(cfg, report, SOL, cli.Terminal(os.ttyname(side), os.ttyname(side))) == expected
        os.close(main), os.close(side)


# --- terminal app --------------------------------------------------------------------------------------


def app(cfg, tmp_path, keys, ran):
    r = session.Router(cfg=cfg, engine=FakeEngine({"retry": CODE}))
    lines = [WORK]
    return repl.App(r, str(tmp_path), key=Keys(*keys), line=lambda *a: lines.pop(0) if lines else "/quit",
                    run=lambda cmd, cwd: ran.append(cmd) or 0, out=lambda *a: None)


def test_the_app_asks(router, tmp_path, capsys):  # noqa: F811
    ran = []
    app(ASK, tmp_path, ["\n", "x", "x"], ran).loop()     # not sent, then dropped
    assert ran == []
    app(ASK, tmp_path, ["\n", "\n", "x"], ran).loop()    # Enter twice is no approval
    assert ran == []
    app(ASK, tmp_path, ["\n", "o", "x"], ran).loop()
    app(ASK, tmp_path, ["\n", "r", "x"], ran).loop()
    assert [cmd[-1] for cmd in ran] == [WORK, "add retry to the refund for [REDACTED:iban]"]
    app(ASK, tmp_path, ["\n", "l", "g"], ran).loop()     # kept local, then rated good
    assert len(ran) == 2 and "local " in capsys.readouterr().out
    rows, _ = export.rows_from_log([json.loads(x) for x in log.LOG.read_text().splitlines()], ASK)
    assert rows[-1]["label"] == "router" and rows[-1]["source"]["target"] == "codex-sol"
    assert IBAN not in log.LOG.read_text()


# --- API -----------------------------------------------------------------------------------------------


@pytest.fixture
def ask_api(api, monkeypatch):  # noqa: F811
    shipped = guard.actions
    monkeypatch.setattr(guard, "actions", lambda cfg: {**shipped(cfg), "personal": "confirm"})
    return api


def test_api_needs_approval(ask_api, monkeypatch):
    call, opened, tmp_path = ask_api
    code, d = call("/api/decide", {"prompt": WORK, "cwd": str(tmp_path)})
    assert code == 200 and d["needs_approval"] == {"found": "1 iban", "choices": ["local", "redact", "once"]}
    run = {"id": d["id"], "mode": "terminal"}
    code, body = call("/api/run", run)
    assert code == 409 and body["needs_approval"]["found"] == "1 iban" and IBAN not in body["error"]
    assert call("/api/pick", {"id": d["id"], "target": "opus"})[0] == 200  # choosing is not sending
    assert call("/api/run", {**run, "target": "claude-opus"})[0] == 409

    code, body = call("/api/approve", {"id": d["id"], "choice": "once"})
    assert code == 200 and body["target"]["name"] == "codex-sol"
    assert call("/api/run", {**run, "target": "claude-opus"})[0] == 409  # approved for another target
    assert opened == []
    assert call("/api/run", run)[0] == 200 and len(opened) == 1
    assert call("/api/run", run)[0] == 409 and len(opened) == 1          # one run only

    assert call("/api/approve", {"id": d["id"], "choice": "nonsense"})[0] == 400
    code, body = call("/api/approve", {"id": d["id"], "choice": "redact"})
    assert code == 200 and "[REDACTED:iban]" in body["prompt"]
    assert call("/api/run", run)[0] == 200 and call("/api/run", run)[0] == 200  # nothing left to approve
    assert call("/api/approve", {"id": d["id"], "choice": "once"})[0] == 400
    assert IBAN not in log.LOG.read_text()


def test_api_keep_local(ask_api):
    call, opened, tmp_path = ask_api
    d = call("/api/decide", {"prompt": WORK, "cwd": str(tmp_path)})[1]
    assert call("/api/approve", {"id": d["id"], "choice": "local"})[1]["target"]["name"] == "local"
    assert call("/api/run", {"id": d["id"], "target": "local", "mode": "oneshot"})[0] == 200
    assert call("/api/run", {"id": d["id"], "mode": "terminal"})[0] == 409 and opened == []


# --- uncertain and config -------------------------------------------------------------------------------


def test_uncertain_numbers():
    number = "1112" + "22333"
    cfg = {**CFG, "guard": {"uncertain": "confirm"}, "sensitivity": {}}
    assert guard.apply({**cfg, "guard": {}}, f"order {number} failed")[1] == []
    prompt, report = guard.apply(cfg, f"order {number} failed")
    assert [(r["kind"], r["action"]) for r in report] == [("possible-id", "confirm")]
    assert guard.settle(cfg, prompt, report, "redact", SOL)[0] == "order [REDACTED:possible-id] failed"
    # With a word before it, it is no longer a guess.
    assert [r["category"] for r in guard.apply(cfg, f"BSN {number}")[1]] == ["personal"]


def test_off_in_a_real_yaml_file(tmp_path):
    import yaml

    f = tmp_path / "targets.yaml"
    f.write_text(yaml.safe_dump(CFG) .replace("secrets: redact", "secrets: off"))
    cfg = config.load(f)
    assert cfg["guard"]["secrets"] is False and guard.apply(cfg, GITHUB) == (GITHUB, [])


@pytest.mark.parametrize("bad", [0, -1, "60", True])
def test_config_refuses_a_wrong_timeout(bad):
    with pytest.raises(ValueError, match="confirm_timeout"):
        config.validate({**CFG, "sensitivity": {"confirm_timeout": bad}})


@pytest.mark.skipif(os.name == "nt", reason="needs a pseudo-terminal")
def test_ask_finds_the_terminal_when_stdin_and_stdout_are_pipes():
    """In a session with a terminal of its own, as a shell gives it."""
    import pty
    import subprocess
    import sys

    code = ("from trivium import cli; t = cli.open_tty(); t.write('question: '); t.flush(); "
            "print('got', cli.read_answer(t, 5).strip())")
    main, side = pty.openpty()

    def own_terminal():
        import fcntl
        import termios

        os.setsid()
        fcntl.ioctl(side, termios.TIOCSCTTY, 0)

    with subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          pass_fds=(side,), preexec_fn=own_terminal, text=True) as proc:
        try:
            assert os.read(main, 100) == b"question: "
            os.write(main, b"o\n")
            # A terminal shows what is typed. On a Mac a program cannot end before that has been read.
            assert os.read(main, 100).startswith(b"o")
            assert proc.communicate(timeout=20)[0] == "got o\n"
        finally:
            proc.kill()  # does nothing after a normal end; a failure must not leave the test waiting
            os.close(main), os.close(side)
