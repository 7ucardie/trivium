"""The guard kind `judged`: the router's own model says whether a prompt is private."""

import copy
import json
import re
from pathlib import Path

import pytest

from trivium import cli, config, guard, judge, log, session
from test_guard import IBAN
from test_guard_confirm import ask, posix  # noqa: F401  (fixture)
from test_runtime import CFG, CODE, QUICK, FakeEngine

ROOT = Path(__file__).parent.parent
SECRET = "retry the mail: Marieke is to be fired and does not know"
PLAIN = "add retry to the mail"
OPUS = CFG["targets"]["claude-opus"]


class Judge(FakeEngine):
    """Finds a text private when it names Marieke."""

    def __init__(self, answers=None, fail=False):
        super().__init__(answers or {"409": QUICK, "retry": CODE})
        self.fail, self.read = fail, []

    def route(self, state, questions):
        if self.fail:
            raise RuntimeError("down")
        probs, timing = super().route(state, questions)
        if judge.KEY in questions:
            self.read.append(state["request"])
            p = 0.9 if "Marieke" in state["request"] else 0.05
            probs[judge.KEY] = {"private": p, "ordinary": 1 - p}
        return probs, timing


def setup(action="confirm", runtime="llamacpp", **guard_actions):
    """llamacpp has a shipped threshold, but nothing local can answer there."""
    cfg = copy.deepcopy(CFG)
    cfg["router"]["runtime"] = runtime
    cfg["guard"] = {"judged": action, **guard_actions}
    config.validate(cfg)
    return cfg


@pytest.fixture(autouse=True)
def own(monkeypatch, tmp_path):
    """Thresholds of this machine; `mlx` gets one, so the local model can answer in these tests."""
    monkeypatch.setenv("TRIVIUM_JUDGED", str(tmp_path / "judged.json"))
    monkeypatch.setattr(log, "LOG", tmp_path / "decisions.jsonl")
    judge._told.clear()
    judge.write(setup(runtime="mlx"), 0.3)


@pytest.fixture
def run(ask):  # noqa: F811
    def go(args, answer=None, cfg=None, fail=False):
        engine = Judge(fail=fail)
        return *ask(args, answer, cfg or setup(), engine), engine
    return go


# --- off by default, and what the config accepts --------------------------------------------------

def test_off_by_default(run):
    assert guard.actions({})["judged"] == guard.actions(CFG)["judged"] == "off"
    assert judge.questions(CFG) == CFG["questions"]
    code, _, records, _, engine = run(["--dry", SECRET], cfg=CFG)
    assert code == 0 and engine.read == [] and records[-1]["guard"] == [] and records[-1]["prompt"] == SECRET


@pytest.mark.parametrize("action, backend", [("redact", "semif"), ("block", "semif"), ("confirm", "laya"), ("warn", "systemone")])
def test_config_refuses(action, backend):
    with pytest.raises(ValueError, match="judged"):
        config.validate({**CFG, "guard": {"judged": action}, "router": {**CFG["router"], "backend": backend}})


# --- the threshold --------------------------------------------------------------------------------

def test_the_shipped_threshold_is_for_one_router_only(monkeypatch, tmp_path):
    monkeypatch.setenv("TRIVIUM_JUDGED", str(tmp_path / "none"))
    assert judge.threshold(setup()) == 0.2
    assert judge.threshold(setup(runtime="mlx")) is None and judge.threshold(setup(runtime="torch")) is None
    other = setup()
    other["router"]["revision"] = "another"
    assert judge.threshold(other) is None
    monkeypatch.setitem(judge.QUESTION, "question", "Another wording?")
    assert judge.threshold(setup()) is None


def test_the_shipped_threshold_is_in_the_package():
    assert '"judged.json"' in (ROOT / "pyproject.toml").read_text()


def test_the_shipped_threshold_meets_the_bar_on_the_stored_scores():
    text = (ROOT / "evals/sensitivity.py").read_text(encoding="utf-8")
    assert judge.QUESTION["question"] in text and all(o in text for o in judge.QUESTION["options"].values())
    names = ["sensitivity-120", "calibration-100", "difficulty-120", "prompts"]
    stored = {}
    for line in (ROOT / "evals/scores/sensitivity-qwen3.5-4b-llamacpp-q4.jsonl").read_text().splitlines():
        r = json.loads(line)
        stored[r["key"]] = r["probs"]["share"]["private"]
    rows = []
    for name in names:
        part = judge.read([str(ROOT / f"evals/{n}.jsonl") for n in {name, "sensitivity-120"}])
        lines = [json.loads(x) for x in (ROOT / f"evals/{name}.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        for i, line in enumerate(lines):
            row = next(r for r in part if r["prompt"] == line["prompt"])
            rows.append({**row, "p": stored[f"{name}:{i}"]})
    held = judge.rates(rows, judge.threshold(setup()), test=True)
    assert held["private"] == (26, 30) and held["alike"] == (0, 30) and held["everyday"][0] == 0
    assert judge.good_enough(held)
    assert abs(judge.choose(rows) - 0.2) < 0.02


def test_writing_a_threshold_keeps_those_of_other_routers():
    judge.write(setup(), 0.4)
    judge.write(setup(), 0.5)
    assert judge.threshold(setup()) == 0.5 and judge.threshold(setup(runtime="mlx")) == 0.3


# --- ask ------------------------------------------------------------------------------------------

def test_warn_goes_on(run, capsys):
    code, _, records, _, engine = run(["--dry", SECRET], cfg=setup("warn"))
    assert code == 0 and "found private-content" in capsys.readouterr().err and records[-1]["prompt"] == SECRET
    assert len(engine.calls) == 1  # one question more, not one call more
    assert judge.KEY not in json.dumps(records)


@pytest.mark.parametrize("flags", [[], ["--to", "opus"], ["--via", "claude"], ["--no-local"], ["-p"]])
def test_confirm_on_every_way_to_a_cloud_model(run, flags, capsys):
    code, ran, records, shown, _ = run([*flags, SECRET], "x\n")
    assert code == 2 and ran == [] and "private-content" in shown and "r) redact" not in shown
    assert records[-1]["prompt"] == "" and "Marieke" not in json.dumps(records)


@posix
def test_ordinary_is_not_asked_and_once_sends(run):
    _, ran, records, shown, _ = run([PLAIN], "x\n")
    assert ran[0][-1] == PLAIN and shown == "" and records[-1]["prompt"] == PLAIN
    _, ran, records, _, _ = run([SECRET], "o\n")
    assert ran[0][-1] == SECRET and records[-1]["approval"] == "once" and records[-1]["prompt"] == ""


def test_local_keeps_it(run, capsys):
    cfg = setup("local", "mlx")
    code, ran, records, _, _ = run([SECRET], cfg=cfg)
    assert code == 0 and ran == [] and records[-1]["target"] == "local" and records[-1]["kept_local"]
    for flags in (["--to", "opus"], ["--via", "codex"], ["--no-local"]):
        assert run([*flags, SECRET], cfg=cfg)[0] == 2
    assert "looks private to the local model" in capsys.readouterr().err
    assert run([SECRET], cfg=setup("local"))[0] == 2  # llamacpp: nothing local can answer


@pytest.mark.parametrize("action, code", [("warn", 0), ("confirm", 2), ("local", 2)])
def test_a_router_that_fails_leaves_the_prompt_unjudged(run, action, code, capsys):
    for flags in ([], ["--to", "opus"]):
        dry = ["--dry"] if action == "warn" else []
        got, ran, records, _, _ = run([*flags, *dry, PLAIN], "", cfg=setup(action, "mlx"), fail=True)
        assert got == code and ran == [], flags
    assert "unjudged-content" in capsys.readouterr().err


def test_a_router_without_a_threshold_judges_nothing(run, capsys):
    cfg = setup("confirm", "torch")
    code, ran, _, shown, _ = run([PLAIN], "", cfg=cfg)
    assert code == 2 and ran == [] and "unjudged-content" in shown and "never measured" in capsys.readouterr().err


def test_no_router_at_all_with_to(ask, capsys):  # noqa: F811
    code, ran, _, _ = ask(["--to", "opus", PLAIN], "", setup(), ImportError("no llama_cpp"))
    assert code == 2 and ran == [] and "no router to judge" in capsys.readouterr().err


# --- long prompts ---------------------------------------------------------------------------------

@pytest.mark.parametrize("length", [10, 2500, 2501, 2700, 5000, 9999, 25000])
def test_every_character_is_read(length):
    text = "".join(chr(0x4E00 + i % 20000) for i in range(length))
    limit = 2500
    seen = cli.state.clip(text, limit) + "".join(judge.rest(text, limit))
    assert set(text) <= set(seen) and all(len(p) <= limit for p in judge.rest(text, limit))


def test_private_in_the_middle_of_a_long_text(run):
    filler = "x = compute(y)  # ordinary code\n" * 200
    code, ran, _, shown, engine = run([PLAIN + "\n" + filler + "Marieke is to be fired" + filler], "")
    assert code == 2 and ran == [] and "private-content" in shown and len(engine.read) > 1


def test_too_long_to_read_is_unjudged():
    engine = Judge()
    found = judge.look(setup(), engine, "word " * 20000, None)
    assert found["kind"] == "unjudged-content" and len(engine.read) == judge.MAX_PARTS + 1


# --- the terminal app and the dashboard -----------------------------------------------------------

def test_session(monkeypatch):
    r = session.Router(cfg=setup(runtime="mlx"), engine=Judge())
    d = r.decide(SECRET, ".")
    assert d["needs_approval"] == {"found": "private-content", "choices": ["local", "once"]}
    with pytest.raises(guard.NeedsApproval, match="looks private"):
        r.command("claude-opus", d["prompt"], False, d["guard"])
    with pytest.raises(ValueError):
        r.approve(d, "claude-opus", "redact")
    r.approve(d, "claude-opus", "once")
    assert r.command("claude-opus", d["prompt"], False, d["guard"])[-1] == SECRET
    assert "Marieke" not in log.LOG.read_text()
    assert r.decide(PLAIN, ".")["needs_approval"] is None
    down = session.Router(cfg=setup(), engine=Judge(fail=True)).decide(PLAIN, ".")
    assert down["needs_approval"]["found"] == "unjudged-content"
    with pytest.raises(guard.LocalOnly):
        session.Router(cfg=setup("local"), engine=Judge()).decide(SECRET, ".")


def test_with_another_finding():
    both = session.Router(cfg=setup(personal="confirm", runtime="mlx"), engine=Judge()).decide(f"{SECRET} {IBAN}", ".")
    assert both["needs_approval"]["choices"] == ["local", "once"]
    secret = [{"category": "judged", "kind": "private-content", "action": "confirm", "count": 1},
              {"category": "secrets", "kind": "password", "action": "confirm", "count": 1}]
    assert guard.choices(secret, OPUS) == []


# --- ask judge ------------------------------------------------------------------------------------

def rows(tmp_path, private="Marieke {}", plain="word {}"):
    path = tmp_path / "mine.jsonl"
    path.write_text("".join(json.dumps({"prompt": t.format(i), "sensitive": s}) + "\n"
                            for i in range(10) for t, s in ((private, True), (private, True), (plain, False), (plain, False))))
    return str(path)


def test_ask_judge(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "load", lambda: setup(runtime="torch"))
    monkeypatch.setattr(cli, "backend", lambda cfg, name=None: Judge())
    good = rows(tmp_path)
    assert cli.cmd_judge([good]) == 0 and judge.threshold(setup(runtime="torch")) is None
    assert cli.cmd_judge([good, "--write"]) == 0
    assert judge.threshold(setup(runtime="torch")) == pytest.approx(0.9)
    assert re.search(r"caught.*10 of 10 +10 of 10", capsys.readouterr().out)
    judge.path().unlink()
    assert cli.cmd_judge([rows(tmp_path, private="Jan {}"), "--write"]) == 1 and not judge.path().exists()
    assert not log.LOG.exists() and "not saved" in capsys.readouterr().out


@pytest.mark.parametrize("text", ['{"prompt": "a"}\n', '{"prompt": "a", "sensitive": "yes"}\n', "{\n", '{"sensitive": true}\n'])
def test_ask_judge_refuses_bad_files(tmp_path, text):
    path = tmp_path / "bad.jsonl"
    path.write_text(text)
    with pytest.raises(SystemExit, match="trivium"):
        cli.cmd_judge([str(path)])
