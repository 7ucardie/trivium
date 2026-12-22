"""The guard action `local`: the local model answers or nobody does, whichever way a target is chosen."""

import json

import pytest

from trivium import cli, export, guard, launch, log, session
from test_apps import api, router  # noqa: F401  (fixtures)
from test_guard import CARD, GITHUB, IBAN
from test_runtime import CFG, CODE, QUICK, FakeEngine

LOCAL = {**CFG, "guard": {"personal": "local"}}
PROMPT = f"what does 409 mean for {IBAN}"
WORK = f"add retry to the refund for {IBAN}"


class BrokenEngine(FakeEngine):
    def route(self, state, questions):
        raise RuntimeError("down")


@pytest.fixture
def local_cli(monkeypatch, tmp_path):
    """The CLI with `personal: local`. conftest fails the test if claude or codex would start."""
    engine = FakeEngine({"409": QUICK, "retry": CODE})
    monkeypatch.setattr(cli, "backend", lambda cfg, name=None: engine)
    monkeypatch.setattr(cli.config, "load", lambda: LOCAL)
    monkeypatch.setattr(log, "LOG", tmp_path / "decisions.jsonl")
    monkeypatch.setattr(cli.state, "repo_name", lambda cwd: "demo")
    return engine, tmp_path / "decisions.jsonl"


def test_a_prompt_meant_for_a_cloud_model_is_answered_locally(local_cli, capsys):
    _, log_file = local_cli
    assert cli.run([WORK]) == 0
    out, err = capsys.readouterr()
    assert "local answer" in out and "kept local: 1 iban" in err and "cannot read your files" in err
    record = json.loads(log_file.read_text())
    assert record["routed"] == "codex-sol" and record["target"] == "local" and record["kept_local"] is True
    assert IBAN not in log_file.read_text() + err and "[REDACTED:iban]" in record["prompt"]


def test_without_a_finding_routing_does_not_change(local_cli, capsys):
    assert cli.run(["--json", "add retry"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["target"] == "codex-sol" and body["kept_local"] is False and body["command"][0] == "codex"


@pytest.mark.parametrize("flags", [["--to", "opus"], ["--to", "gpt-6-sol"], ["--via", "claude"],
                                   ["--via", "codex"], ["--no-local"], ["--to", "local", "--via", "codex"]])
@pytest.mark.parametrize("mode", [[], ["-p"], ["--json"], ["--dry"]])
def test_flags_cannot_send_it_to_a_cloud_model(local_cli, capsys, flags, mode):
    engine, log_file = local_cli
    assert cli.run([*flags, *mode, PROMPT]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "1 iban" in err and IBAN not in err
    assert engine.calls == [] and not log_file.exists()


def test_to_local_and_json_and_ask(local_cli, capsys, monkeypatch):
    assert cli.run(["--to", "local", PROMPT]) == 0
    assert "local answer" in capsys.readouterr().out
    assert cli.run(["--json", WORK]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["command"] is None and body["alternatives"] == [["local", 1.0]]
    monkeypatch.setattr(cli, "pick", lambda *a: pytest.fail("there is nothing to pick"))
    assert cli.run(["--ask", WORK]) == 0


@pytest.mark.parametrize("change", [{"runtime": "llamacpp"}, {"backend": "laya"}, {"backend": "systemone"}])
def test_refuses_when_nothing_local_can_answer(local_cli, capsys, monkeypatch, tmp_path, change):
    cfg = {**LOCAL, "router": {**CFG["router"], **change}}
    monkeypatch.setattr(cli.config, "load", lambda: cfg)
    monkeypatch.setattr(cli, "backend", lambda *a: pytest.fail("the router must not see the prompt"))
    assert cli.run(["-p", PROMPT]) == 2
    assert "nothing was sent" in capsys.readouterr().err
    with pytest.raises(guard.LocalOnly):
        session.Router(cfg=cfg, engine=FakeEngine()).decide(PROMPT, str(tmp_path))


def test_refuses_without_a_local_target():
    targets = {n: t for n, t in CFG["targets"].items() if t["vendor"] != "local"}
    _, report = guard.apply(LOCAL, PROMPT)
    with pytest.raises(guard.LocalOnly):
        guard.local_target({**LOCAL, "targets": targets}, report)


def test_a_failing_router_does_not_use_the_fallback(local_cli, capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "backend", lambda *a: BrokenEngine())
    assert cli.run(["-p", PROMPT]) == 2
    assert "must stay local" in capsys.readouterr().err
    with pytest.raises(guard.LocalOnly):
        session.Router(cfg=LOCAL, engine=BrokenEngine()).decide(PROMPT, str(tmp_path))
    assert not local_cli[1].exists()


@pytest.mark.parametrize("target", [n for n, t in CFG["targets"].items() if t["vendor"] != "local"])
def test_no_command_is_built_for_any_cloud_target(target):
    _, report = guard.apply(LOCAL, PROMPT)
    with pytest.raises(guard.LocalOnly):
        launch.argv(CFG["targets"][target], PROMPT, one_shot=True, guarded=report)


def test_api_refuses_a_cloud_target(api, monkeypatch):  # noqa: F811
    call, opened, tmp_path = api
    shipped = guard.actions
    monkeypatch.setattr(guard, "actions", lambda cfg: {**shipped(cfg), "personal": "local"})
    code, d = call("/api/decide", {"prompt": WORK, "cwd": str(tmp_path)})
    assert code == 200 and d["kept_local"] and d["target"]["name"] == "local"
    assert [a["name"] for a in d["alternatives"]] == ["local"]
    for path, body in [("/api/pick", {"target": "opus"}),
                       ("/api/run", {"target": "claude-opus", "mode": "terminal"}),
                       ("/api/run", {"target": "codex-sol", "mode": "oneshot"})]:
        code, error = call(path, {"id": d["id"], **body})
        assert code == 400 and "1 iban" in error["error"] and IBAN not in error["error"]
    code, text = call("/api/run", {"id": d["id"], "mode": "oneshot"})
    assert code == 200 and "local " in text and opened == []
    assert IBAN not in log.LOG.read_text()


def test_redact_and_local_together():
    prompt, report = guard.apply(LOCAL, f"use {GITHUB} to refund {CARD}")
    assert GITHUB not in prompt and CARD in prompt  # the local model may read the card, not the token
    assert guard.for_log(LOCAL, prompt, report) == "use [REDACTED:github-token] to refund [REDACTED:card-number]"
    assert guard.describe(report) == "redacted 1 github-token, kept local for 1 card-number"


def test_a_finding_in_the_middle_of_a_long_prompt_counts():
    _, report = guard.apply(LOCAL, "word " * 1000 + IBAN + " word" * 1000)
    assert guard.local_target(LOCAL, report) == "local"


def test_block_wins_over_local():
    with pytest.raises(guard.Blocked) as error:
        guard.apply({**CFG, "guard": {"personal": "local", "secrets": "block"}}, f"{GITHUB} {IBAN}")
    assert not isinstance(error.value, guard.LocalOnly)


def test_a_good_rating_does_not_confirm_the_router(tmp_path, monkeypatch):
    monkeypatch.setattr(log, "LOG", tmp_path / "decisions.jsonl")
    r = session.Router(cfg=LOCAL, engine=FakeEngine({"retry": CODE}))
    r.rate(r.decide(WORK, str(tmp_path))["id"], "good")
    rows, _ = export.rows_from_log([json.loads(x) for x in log.LOG.read_text().splitlines()], CFG)
    assert rows[0]["label"] == "router" and rows[0]["needs_review"]
