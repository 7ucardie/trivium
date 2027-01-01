"""Targets with a base_url, such as Splash on a Mac: reached, replaced when down, and guarded like the rest."""

import http.server
import json
import os
import stat
import threading
from pathlib import Path

import pytest

from trivium import cli, config, guard, launch, policy, session, stream
from test_guard import IBAN
from test_guard_confirm import ask, posix  # noqa: F401  (fixture)
from test_runtime import CFG, CODE, QUICK, FakeEngine

PERSONAL = f"409 for {IBAN}"
WORK = f"add retry to the refund for {IBAN}"
DOWN = "http://127.0.0.1:9"


@pytest.fixture(autouse=True)
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "SETTINGS_DIR", tmp_path / "settings")
    monkeypatch.setenv("SPLASH_API_KEY", "s3cret")
    return tmp_path / "settings"


@pytest.fixture
def splash():
    """A stand-in for the server; .asked holds the bodies of the messages it got."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/health" else 404)
            self.end_headers()

        def do_POST(self):
            assert self.path == "/v1/messages" and self.headers["authorization"] == "Bearer s3cret"
            srv.asked.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
            self.send_response(200)
            self.end_headers()
            for text in ("409 is ", "Conflict"):
                e = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}
                self.wfile.write(f"event: x\ndata: {json.dumps(e)}\n\n".encode())

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.asked, srv.url = [], f"http://127.0.0.1:{srv.server_port}/v1/"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


def setup(url, personal="warn", route=True, runtime="mlx", **extra):
    """The shipped config with a splash target; with route, every rule goes there."""
    t = {"vendor": "claude", "tier": "local", "model": "qwen", "base_url": url, **extra}
    cfg = {**CFG, "router": {**CFG["router"], "runtime": runtime, "correction": False}, "guard": {"personal": personal},
           "targets": {**CFG["targets"], "splash": t}}
    if route:
        cfg["rules"] = [{"when": {}, "to": "splash"}]
    config.validate(cfg)
    return cfg


def app(cfg):
    return session.Router(cfg=cfg, engine=FakeEngine({"409": QUICK, "retry": CODE}))


# --- the command and the settings file ------------------------------------------------------------

def test_command_points_claude_code_at_the_server(settings):
    t = setup("http://mymac.local:8000/v1/", context=131072)["targets"]["splash"]
    cmd = launch.argv(t, "hi", one_shot=True, guarded=[])
    assert cmd[:4] == ["claude", "--model", "qwen", "--settings"] and cmd[-2:] == ["-p", "hi"]
    assert "s3cret" not in " ".join(cmd)
    env = json.loads(Path(cmd[4]).read_text())["env"]
    assert env["ANTHROPIC_BASE_URL"] == "http://mymac.local:8000" and env["ANTHROPIC_AUTH_TOKEN"] == "s3cret"
    assert env["ANTHROPIC_API_KEY"] == ""  # your own Anthropic key does not go to the server
    assert env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "131072"
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(cmd[4]).st_mode) == 0o600
    assert "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC" not in env
    private = launch.server_settings({**t, "private": True})
    assert json.loads(private.read_text())["env"]["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"


@pytest.mark.parametrize("bad", [
    {"vendor": "codex"}, {"base_url": "file:///etc/passwd"}, {"fallback": "splash"}, {"fallback": "nope"}, {"private": "yes"}])
def test_config_refuses(bad):
    with pytest.raises(ValueError, match="splash"):
        setup(DOWN, **bad) if "base_url" not in bad else setup(bad["base_url"])


def test_private_needs_a_server_of_its_own():
    opus = {**CFG["targets"]["claude-opus"], "private": True}
    with pytest.raises(ValueError, match="base_url"):
        config.validate({**CFG, "targets": {**CFG["targets"], "claude-opus": opus}})


def test_via_and_no_local_mean_anthropic():
    cfg = setup(DOWN)
    assert policy.via(cfg, "local", "claude") == policy.via(cfg, "splash", "claude") == "claude-haiku"


# --- answers and reachability ---------------------------------------------------------------------

def test_answers_a_prompt_without_tools_directly(splash):
    r = app(setup(splash.url))
    d = r.decide("what is 409", ".")
    assert d["target"]["name"] == "splash" and r.direct("splash", d["answers"])
    events = list(r.one_shot("splash", d["prompt"], ".", d["guard"], d["answers"]))
    assert "".join(t for k, t in events if k == "text") == "409 is Conflict"
    assert splash.asked[0]["model"] == "qwen"
    work = r.decide("add retry", ".")
    assert not r.direct("splash", work["answers"]) and not r.direct("claude-haiku", d["answers"])


def test_a_server_that_is_down_is_an_error_not_a_crash():
    r = app(setup(DOWN))
    d = r.decide("what is 409", ".")
    assert list(r.one_shot("splash", d["prompt"], ".", [], d["answers"]))[-1][0] == "error"


def test_stream_reports_thinking_once_and_errors():
    lines = ['data: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"a"}}'] * 2 + [
        "data: {cut", 'data: {"type":"error","error":{"message":"busy"}}']
    assert list(stream.anthropic_events(lines)) == [("status", "thinking"), ("error", "busy")]


def test_fallback_when_down(splash):
    d = app(setup(DOWN, fallback="claude-haiku")).decide("what is 409", ".")
    assert d["target"]["name"] == "claude-haiku" and "splash unreachable" in d["reason"]
    assert app(setup(splash.url, fallback="claude-haiku")).decide("what is 409", ".")["target"]["name"] == "splash"


# --- the guard: a server is a cloud model unless you marked it private ----------------------------

def test_not_private_never_gets_what_must_stay_local(splash):
    r = app(setup(splash.url, "local"))
    d = r.decide(PERSONAL, ".")
    assert d["target"]["name"] == "local" and d["kept_local"]
    with pytest.raises(guard.LocalOnly):  # also on the direct path, where no command is built
        list(r.one_shot("splash", d["prompt"], ".", d["guard"], d["answers"]))
    assert splash.asked == []


def test_not_private_needs_approval_for_a_direct_answer(splash):
    r = app(setup(splash.url, "confirm"))
    d = r.decide(PERSONAL, ".")
    with pytest.raises(guard.NeedsApproval, match="server http"):
        list(r.one_shot("splash", d["prompt"], ".", d["guard"], d["answers"]))
    assert splash.asked == []
    r.approve(d, "splash", "once")
    other = {**r.cfg["targets"]["splash"], "base_url": "http://elsewhere:8000"}
    assert guard.pending(d["guard"], other)  # the same model on another server was not agreed to
    assert list(r.one_shot("splash", d["prompt"], ".", d["guard"], d["answers"])) and len(splash.asked) == 1


def test_private_gets_it_when_the_router_picks_it(splash):
    for action in ("local", "confirm"):
        r = app(setup(splash.url, action, private=True))
        d = r.decide(PERSONAL, ".")
        assert d["target"]["name"] == "splash" and d["target"]["stays_local"]
        assert list(r.one_shot("splash", d["prompt"], ".", d["guard"], d["answers"]))[-1] == ("text", "Conflict")
    assert IBAN in splash.asked[0]["messages"][0]["content"]


def test_private_takes_over_where_nothing_local_can_answer(splash):
    cfg = setup(splash.url, "local", route=False, runtime="llamacpp", private=True)
    d = app(cfg).decide(WORK, ".")
    assert d["target"]["name"] == "splash" and "cannot read" not in d["reason"]
    assert app({**cfg, "router": {**cfg["router"], "runtime": "mlx"}}).decide(WORK, ".")["target"]["name"] == "local"


def test_private_and_down_never_falls_back_to_a_cloud_model():
    cfg = setup(DOWN, "local", private=True, fallback="claude-haiku")
    d = app(cfg).decide(PERSONAL, ".")
    assert d["target"]["name"] == "local" and "unreachable" in d["reason"]
    with pytest.raises(guard.LocalOnly, match="nothing was sent"):
        app({**cfg, "router": {**cfg["router"], "runtime": "llamacpp"}}).decide(PERSONAL, ".")


def test_private_and_down_asks_before_the_cloud_fallback():
    d = app(setup(DOWN, "confirm", private=True, fallback="claude-haiku")).decide(PERSONAL, ".")
    assert d["target"]["name"] == "claude-haiku" and guard.pending(d["guard"], CFG["targets"]["claude-haiku"])


def test_a_system_one_server_still_never_reads_it(splash):
    cfg = setup(splash.url, "local", private=True)
    cfg["router"] = {**cfg["router"], "backend": "systemone"}
    r = app(cfg)
    with pytest.raises(guard.LocalOnly):
        r.decide(PERSONAL, ".")
    assert r.engine.calls == []


# --- the command line -----------------------------------------------------------------------------

def test_ask_private(ask, splash, capsys):
    code, ran, records, _ = ask([PERSONAL], None, setup(splash.url, "local", private=True))
    assert code == 0 and ran == [] and "409 is Conflict" in capsys.readouterr().out
    assert records[-1]["target"] == "splash" and IBAN not in json.dumps(records)
    code, ran, _, _ = ask(["--to", "splash", WORK], None, setup(splash.url, "local", private=True))
    if os.name != "nt":
        assert ran[0][0] == "claude" and "--settings" in ran[0]


def test_ask_refuses(ask, splash, capsys):
    assert ask(["--to", "splash", PERSONAL], None, setup(splash.url, "local"))[0] == 2
    down = setup(DOWN, "local", runtime="llamacpp", private=True, fallback="claude-haiku")
    for flags in ([], ["--to", "splash"]):
        code, ran, _, _ = ask([*flags, PERSONAL], None, down)
        assert code == 2 and ran == [] and "does not answer" in capsys.readouterr().err
    assert ask([PERSONAL], "", setup(splash.url, "confirm"))[0] == 2
    assert splash.asked == []


@posix
def test_ask_keep_local_can_mean_the_private_server(ask, splash):
    cfg = setup(splash.url, "confirm", route=False, runtime="llamacpp", private=True)
    _, ran, records, shown = ask(["--to", "opus", PERSONAL], "l\n", cfg)
    assert "keep it local" in shown and records[-1]["target"] == "splash" and records[-1]["kept_local"]
    assert "--settings" in ran[0] and "qwen" in ran[0]  # --to asks no router, so Claude Code opens


def test_ask_no_local_skips_the_private_server(ask, splash, capsys):
    assert ask(["--no-local", "--dry", "what is 409"], None, setup(splash.url, private=True))[2][-1]["target"] == "claude-haiku"


# --- a server that is no chat model ---------------------------------------------------------------

def test_direct_never_opens_claude_code(ask, splash, capsys):
    cfg = setup(splash.url, route=False, direct=True)
    code, ran, _, _ = ask(["--to", "splash", WORK], None, cfg)
    assert code == 0 and ran == [] and "409 is Conflict" in capsys.readouterr().out
    assert app(cfg).direct("splash", None)


def test_direct_never_stands_in_for_the_local_model(splash):
    cfg = setup(splash.url, "local", route=False, runtime="llamacpp", private=True, direct=True)
    with pytest.raises(guard.LocalOnly):
        app(cfg).decide(WORK, ".")
    # With a local model to fall back on, the router may choose it for a question like this one.
    cfg = setup(splash.url, "local", private=True, direct=True)
    assert app(cfg).decide(WORK, ".")["target"]["name"] == "splash"  # chosen for this question, and private


def test_direct_needs_a_server_and_a_yes_or_no():
    opus = {**CFG["targets"]["claude-opus"], "direct": True}
    with pytest.raises(ValueError, match="base_url"):
        config.validate({**CFG, "targets": {**CFG["targets"], "claude-opus": opus}})
    with pytest.raises(ValueError, match="direct"):
        setup(DOWN, direct="yes")
