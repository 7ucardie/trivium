"""The router on another machine: what that machine offers over the network, and how this one uses it."""

import copy
import http.client
import json
import threading
import time

import pytest

from trivium import cli, config, guard, log, security, server, session
from test_guard import IBAN
from test_runtime import CFG, QUICK, FakeEngine

PROMPT = f"409 for {IBAN}"


@pytest.fixture(autouse=True)
def tokens(monkeypatch, tmp_path):
    monkeypatch.setenv("TRIVIUM_TOKEN_FILE", str(tmp_path / "api-token"))
    monkeypatch.setenv("TRIVIUM_ROUTER_TOKEN_FILE", str(tmp_path / "router-token"))
    monkeypatch.setattr(log, "LOG", tmp_path / "decisions.jsonl")
    monkeypatch.setenv("TRIVIUM_ROUTER_TOKEN", security.router_token())


@pytest.fixture
def mac():
    """The other machine: mlx, so its local model can answer."""
    engine = FakeEngine({"409": QUICK})
    httpd = server.make_remote_server(engine, "127.0.0.1", 0, "semif", CFG)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    httpd.engine, httpd.url = engine, f"http://127.0.0.1:{httpd.server_port}"
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def here(url, **guard_actions):
    """This machine: llamacpp, so on its own nothing local can answer."""
    cfg = copy.deepcopy(CFG)
    cfg["router"].update(url=url, runtime="llamacpp")
    cfg["guard"] = guard_actions
    config.validate(cfg)
    return cfg


def call(httpd, method, path, token=None, body=None, **headers):
    c = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
    c.request(method, path, body=body, headers={**({security.TOKEN_HEADER: token} if token else {}), **headers})
    r = c.getresponse()
    return r.status, r.read().decode()


# --- what the other machine offers ----------------------------------------------------------------

@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765", "mymac.tail.ts.net:8766"])
def test_no_dashboard_and_no_api_whatever_the_host_header_says(mac, host):
    api, router = security.token(), security.router_token()
    for path in ("/", "/status", "/api/targets", "/api/decisions", "/favicon.ico"):
        for token in (None, api, router):
            status, text = call(mac, "GET", path, token, Host=host)
            assert status == (404 if token == router else 401)
            assert api not in text and router not in text
    for path in ("/api/decide", "/api/run", "/api/targets"):
        assert call(mac, "POST", path, router, "{}", Host=host)[0] == 404


def test_every_path_needs_the_router_token(mac):
    assert security.token() != security.router_token()
    for method, path in (("GET", "/health"), ("POST", "/route"), ("POST", "/generate")):
        for token in (None, "wrong", "\u00e9", security.token()):
            assert call(mac, method, path, token, "{}")[0] == 401
    assert mac.engine.calls == []


def test_the_router_token_opens_nothing_on_the_own_server():
    httpd = server.make_server(FakeEngine(), 0, cfg=CFG)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        assert httpd.server_address[0] == "127.0.0.1"
        assert call(httpd, "GET", "/api/targets", security.router_token())[0] == 401
    finally:
        httpd.shutdown()


def test_bad_bodies(mac):
    token = security.router_token()
    assert call(mac, "POST", "/route", token)[0] == 413
    assert call(mac, "POST", "/route", token, "{}", **{"Content-Length": str(10**9)})[0] == 413
    for body in ("{", "[]", "{}"):
        assert call(mac, "POST", "/route", token, body)[0] == 400


def test_waits_for_an_address_that_is_not_there_yet(monkeypatch, capsys):
    tries = []

    class Up:
        def serve_forever(self):
            tries.append("served")

    def make(*a):
        tries.append("try")
        if len(tries) < 3:
            raise OSError("no such address")
        return Up()

    monkeypatch.setattr(server, "make_remote_server", make)
    server.serve_remote(None, "100.64.0.5", 8766, "semif", CFG, wait=0)
    assert tries == ["try", "try", "try", "served"] and capsys.readouterr().err.count("cannot listen") == 1


@pytest.mark.parametrize("bad", [
    {"url": "mymac:8766"}, {"url": "http://mymac:8766/api"}, {"url": "file:///x"}, {"url": "http://me:pw@mymac"},
    {"remote_listen": "8766"}, {"remote_listen": "0.0.0.0:8765"}, {"url": "http://a:1", "remote_listen": "a:1"}])
def test_config_refuses(bad):
    with pytest.raises(ValueError, match="router"):
        config.validate({**CFG, "router": {**CFG["router"], **bad}})


# --- how this machine uses it ---------------------------------------------------------------------

def test_routes_and_answers_there(mac):
    cfg = here(mac.url)
    r = session.Router(cfg=cfg)
    d = r.decide("what is 409", ".")
    assert d["target"]["name"] == "local" and mac.url in d["target"]["where"]
    assert "".join(t for k, t in r.one_shot("local", "hi", ".", []) if k == "text").strip()
    # The scores are those of the other router, so its correction model and its abilities count.
    assert config.measured_router(cfg, "semif") == config.measured_router(CFG, "semif")


def test_what_must_stay_local_goes_to_your_own_other_machine(mac):
    d = session.Router(cfg=here(mac.url, personal="local")).decide(PROMPT, ".")
    assert d["target"]["name"] == "local" and d["kept_local"]


@pytest.mark.parametrize("problem, why", [("down", "does not answer"), ("token", "refuses the token"), ("backend", "uses the semif")])
def test_uses_this_machine_when_the_other_cannot_be_used(mac, monkeypatch, capsys, problem, why):
    cfg = here("http://127.0.0.1:9" if problem == "down" else mac.url)
    if problem == "token":
        monkeypatch.setenv("TRIVIUM_ROUTER_TOKEN", "wrong")
    if problem == "backend":
        cfg["router"]["backend"] = "laya"
    own = FakeEngine({"409": QUICK})
    monkeypatch.setattr(cli, "load_engine", lambda c, name: own)
    monkeypatch.setattr(server.Remote, "alive", (lambda real: lambda self: bool(self.url) and real(self))(server.Remote.alive))
    assert cli.backend(cfg) is own and why in capsys.readouterr().err
    assert cfg["router"]["runtime"] == "llamacpp"


def no_model(monkeypatch):
    def fail(cfg, name):
        raise ImportError("no llama_cpp")
    monkeypatch.setattr(cli, "load_engine", fail)
    monkeypatch.setattr(server.Remote, "alive", lambda self: False)


def test_no_router_anywhere_means_the_fallback_but_never_for_a_local_prompt(monkeypatch):
    no_model(monkeypatch)
    down = "http://127.0.0.1:9"
    d = session.Router(cfg=here(down)).decide("what is 409", ".")
    assert d["target"]["name"] == CFG["fallback"] and "router failed" in d["reason"]
    with pytest.raises(guard.LocalOnly):
        session.Router(cfg=here(down, personal="local")).decide(PROMPT, ".")
    with pytest.raises(ImportError):  # without router.url a missing model is an error, as before
        cli.backend(here(None))


def test_going_away_later_means_the_fallback_too(mac):
    r = session.Router(cfg=here(mac.url))
    r.engine
    mac.shutdown(), mac.server_close()
    assert r.decide("what is 409", ".")["target"]["name"] == CFG["fallback"]
    assert list(r.one_shot("local", "hi", ".", []))[-1][0] == "error"


def test_ask_uses_it(mac, monkeypatch, capsys):
    for args, action in ((["what is 409"], "warn"), ([PROMPT], "local"), (["--to", "local", PROMPT], "local")):
        cfg = here(mac.url, personal=action)
        monkeypatch.setattr(cli.config, "load", lambda: cfg)
        assert cli.run(args) == 0
        assert capsys.readouterr().out.strip()
    assert IBAN not in log.LOG.read_text()


def test_ask_token(capsys):
    assert cli.cmd_token(["--router"]) == 0 and capsys.readouterr().out.strip() == security.router_token()
    assert cli.cmd_token([]) == 0 and capsys.readouterr().out.strip() == security.token()


def test_serve_starts_the_second_server_only_when_asked(monkeypatch):
    started = []
    monkeypatch.setattr(server, "serve_remote", lambda *a: started.append(a[1:3]))
    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", lambda self: self.server_close())
    server.serve(FakeEngine(), 0, "semif", CFG)
    assert started == []
    server.serve(FakeEngine(), 0, "semif", {**CFG, "router": {**CFG["router"], "remote_listen": "100.64.0.5:8766"}})
    time.sleep(0.05)
    assert started == [("100.64.0.5", 8766)]
