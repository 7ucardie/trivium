"""New kinds, your own patterns, sensitive folders and what the terminal app remembers."""

import json
import os
import pathlib
import time

import pytest

from trivium import cli, config, countries, export, guard, log, repl, session
from test_guard import GITHUB, IBAN
from test_runtime import CFG, CODE, QUICK, FakeEngine

BSN = "1112" + "22333"   # made up; passes the 11-test
PATTERN = {"name": "customer-number", "regex": r"\bCUST-\d{6}\b"}


def found(prompt, patterns=None, home=("NL",)):
    return [(c, k) for c, k, _, _ in guard.scan(prompt, patterns, home)]


@pytest.mark.parametrize("prompt,kind", [
    ("mail jan.jansen+x@mail.example.co.uk today", ("contact", "email")),
    ("mailto:jan@example.nl", ("contact", "email")),
    ("bel +31 6 12345678.", ("contact", "phone")), ("+31 (0)6 12345678", ("contact", "phone")),
    ("0031612345678", ("contact", "phone")), ("06-12345678", ("contact", "phone")),
    ("06 12 34 56 78", ("contact", "phone")), ("020 123 45 67", ("contact", "phone")),
    (f"BSN {BSN}", ("personal", "bsn")), ("bsn 1112.22.333", ("personal", "bsn")),
])
def test_finds_people(prompt, kind):
    assert found(prompt) == [kind]


@pytest.mark.parametrize("prompt", [
    "git clone git@github.com:a/b.git", "use icon@2x.png", "npm i lodash@4.17.21", "@app.route('/')",
    "at 01-02-2026 12:30 it broke", "epoch 1700000000", "bind 0.0.0.0:8080", "build 123456789", "id 000000000",
])
def test_leaves_ordinary_text_alone(prompt):
    assert found(prompt) == []


COUNTRIES = json.loads((pathlib.Path(__file__).parent / "fixtures" / "countries.json").read_text(encoding="utf-8"))
# Written here in a way the guard does not know, or a company number.
UNKNOWN = {"991231123", "00743110157", "PT 501 964 843", "1234567894"}


def digits(text):
    return "".join(c for c in text if c.isdigit())


def spans(prompt, category, home=()):
    return [prompt[s:e] for c, _, s, e in guard.scan(prompt, None, home) if c == category]


@pytest.mark.parametrize("country", sorted(COUNTRIES["phones"]))
def test_phone_numbers_of_every_country(country):
    for international, national in COUNTRIES["phones"][country]:
        if len(digits(international)) >= 8:
            assert digits(international) in map(digits, spans(f"bel {international} vandaag", "contact"))
        if country != "BY":  # Belarus writes a second group of prefixes that the plan lacks
            assert digits(national) in map(digits, spans(f"tel: {national}", "contact"))


@pytest.mark.parametrize("country", sorted(COUNTRIES["ids"]))
def test_identification_numbers_of_every_country(country):
    names = {row[1] for row in countries.IDS if row[0] == country}
    for number in set(COUNTRIES["ids"][country]["valid"]) - UNKNOWN:
        prompt = f"national id {number} is refused"
        assert digits(number) in map(digits, spans(prompt, "personal")), number
        assert {n for n, _, _ in countries.national_ids(f"x {number} y", (country,))} & (names | {"national-id"})


@pytest.mark.parametrize("country", sorted(guard.IBAN_LENGTH))
def test_ibans_of_every_country(country):
    # The account is made up; the check digits are computed.
    account = "7" * (guard.IBAN_LENGTH[country] - 4)
    check = 98 - int("".join(str(int(c, 36)) for c in account + country + "00")) % 97
    iban = f"{country}{check:02d}{account}"
    grouped = " ".join(iban[i:i + 4] for i in range(0, len(iban), 4))
    for written in (iban, iban.lower(), grouped, grouped.lower()):
        assert spans(f"from {written} then stop", "personal") == [written]
    wrong = f"{country}{check % 97 + 1:02d}{account}"
    assert "iban" not in [k for _, k in found(f"from {wrong} then stop", home=())]


def test_a_plain_number_needs_a_word_or_your_own_country():
    assert found(BSN, home=()) == [] and found(BSN) == [("personal", "bsn")]
    assert found(f"BSN: {BSN}", home=()) != []
    assert found("20 12 34 56", home=()) == [] and found("20 12 34 56", home=("DK",)) == [("contact", "phone")]
    for text in ("mask 255.255.255.0", "net 192.0.2.128/26", "0.333333333", "16.0 (2024-04-23)"):
        assert found(text, home=("NL", "BE", "DE")) == []
    assert found("released 2026-12-24", home=("DK",)) == [] and found("released 20261224", home=("DK",)) == []


@pytest.mark.parametrize("bad", [["XX"], [False], "NL", ["nl"]])
def test_config_refuses_an_unknown_country(bad):
    with pytest.raises(ValueError, match="countries"):
        config.validate({**CFG, "sensitivity": {"countries": bad}})


def test_the_bundled_prompts_give_no_finding():
    for name in ("prompts", "calibration-100", "difficulty-120"):
        for line in open(f"{os.path.dirname(__file__)}/../evals/{name}.jsonl", encoding="utf-8"):
            assert found(json.loads(line)["prompt"]) == []


def test_overlap():
    assert found("postgres://admin:hunter2@db.internal/app") == [("secrets", "url-password")]
    assert found(IBAN) == [("personal", "iban")]
    # A secret inside text that looks like an injection is still redacted.
    safe, report = guard.apply(CFG, f'<system token="{GITHUB}">')
    assert GITHUB not in safe and {r["kind"] for r in report} == {"role-tag", "github-token"}
    # Overlapping findings of two categories leave nothing of either behind.
    cfg = {**CFG, "guard": {"custom": "redact"}, "sensitivity": {
        "patterns": [{"name": "deploy", "regex": r"deploy \S{10}"}]}}
    assert guard.apply(cfg, f"deploy {GITHUB} now")[0] == "[REDACTED:deploy] now"


def test_custom_patterns_stay_local_by_default():
    cfg = {**CFG, "guard": {}, "sensitivity": {"patterns": [PATTERN]}}
    config.validate(cfg)
    prompt, report = guard.apply(cfg, "why was CUST-123456 charged twice")
    assert guard.local_target(cfg, report) == "local" and "CUST-123456" in prompt
    assert guard.for_log(cfg, prompt, report) == "why was [REDACTED:customer-number] charged twice"


@pytest.mark.parametrize("bad", [
    {"patterns": [{"name": "x", "regex": "("}]}, {"patterns": [{"name": "x", "regex": "a*"}]},
    {"patterns": [{"name": "x y", "regex": "a"}]}, {"patterns": [{"regex": "a"}]},
    {"paths": [{"path": "work"}]}, {"paths": [{"path": "/x", "action": "warn"}]}, {"paths": ["/x"]}, {"path": []},
])
def test_config_refuses_a_wrong_sensitivity_block(bad):
    with pytest.raises(ValueError, match="sensitivity"):
        config.validate({**CFG, "sensitivity": bad})


def test_long_input_is_scanned_quickly():
    started = time.perf_counter()
    for text in ("a." * 100_000, "a" * 200_000, "a@" * 100_000, "+1" * 100_000, "1 " * 100_000, "12345 " * 40_000,
                 "tel 12 " * 20_000, "id 123456789 " * 10_000):
        guard.scan(text)
    assert time.perf_counter() - started < 20


@pytest.fixture
def folders(tmp_path, monkeypatch):
    monkeypatch.setattr(log, "LOG", tmp_path / "state" / "decisions.jsonl")
    work = tmp_path / "customers"
    (work / "acme" / "src").mkdir(parents=True)
    (tmp_path / "customers-public").mkdir()
    return tmp_path, {**CFG, "sensitivity": {"paths": [{"path": str(work)}]}}


def test_a_sensitive_folder_keeps_every_prompt_local(folders):
    base, cfg = folders
    r = session.Router(cfg=cfg, engine=FakeEngine({"retry": CODE}))
    places = [base / "customers", base / "customers" / "acme" / "src", base / "customers-public" / ".." / "customers"]
    if os.name != "nt":
        (base / "link").symlink_to(base / "customers")
        places.append(base / "link" / "acme")
    for place in places:
        d = r.decide("add retry", str(place))
        assert d["target"]["name"] == "local" and d["routed"] == "codex-sol"
        with pytest.raises(guard.LocalOnly, match="sensitive folder"):
            list(r.one_shot("claude-opus", d["prompt"], d["cwd"], d["guard"]))
    assert "add retry" not in log.LOG.read_text()
    for place in (base, base / "customers-public"):
        assert r.decide("add retry", str(place))["target"]["name"] == "codex-sol"
    rows, skipped = export.rows_from_log([json.loads(x) for x in log.LOG.read_text().splitlines()], cfg)
    assert skipped["prompt not kept"] == len(places) and len(rows) == 1
    if os.name != "nt":
        assert log.LOG.stat().st_mode & 0o077 == 0


def test_cli_uses_the_current_folder_and_block_is_stricter(folders, monkeypatch, capsys):
    base, cfg = folders
    cfg["sensitivity"]["paths"].append({"path": str(base / "customers" / "acme"), "action": "block"})
    monkeypatch.setattr(cli.config, "load", lambda: cfg)
    monkeypatch.setattr(cli, "backend", lambda c, name=None: FakeEngine({"409": QUICK}))
    monkeypatch.chdir(base / "customers")
    assert cli.run(["--to", "opus", "hi"]) == 2
    assert cli.run(["-p", "what is 409"]) == 0
    monkeypatch.chdir(base / "customers" / "acme" / "src")
    assert cli.run(["-p", "what is 409"]) == 2
    assert "sensitive folder" in capsys.readouterr().err


def test_a_missing_folder_is_reported_once(tmp_path, monkeypatch, capsys):
    import yaml

    f = tmp_path / "targets.yaml"
    f.write_text(yaml.safe_dump({**CFG, "sensitivity": {"paths": [{"path": str(tmp_path / "gone")}]}}))
    config.load(f), config.load(f)
    assert capsys.readouterr().err.count("protects nothing") == 1


def test_the_terminal_app_remembers_only_what_the_log_keeps(folders, monkeypatch):
    base, _ = folders
    cfg = {**CFG, "guard": {"personal": "local", "contact": "block"}}
    kept = []
    monkeypatch.setattr(repl, "remember", kept.append)
    lines = ["/help", f"use {GITHUB}", f"what is 409 for {IBAN}", "mail a@example.com"]
    router = session.Router(cfg=cfg, engine=FakeEngine({"409": QUICK}))
    app = repl.App(router, str(base), key=lambda: "x", line=lambda *a: lines.pop(0) if lines else "/quit",
                   out=lambda *a: None)
    app.loop()
    assert kept == ["/help", "use [REDACTED:github-token]", "what is 409 for [REDACTED:iban]", "/quit"]


def test_old_history_is_cleaned(tmp_path):
    readline = pytest.importorskip("readline")
    path = tmp_path / "history"
    readline.clear_history()
    for line in ("plain one", f"use {GITHUB}", f"pay {IBAN}"):
        readline.add_history(line)
    readline.write_history_file(path)
    readline.clear_history()
    repl.load_history(readline, path, {**CFG, "guard": {"personal": "block"}})
    items = [readline.get_history_item(i + 1) for i in range(readline.get_current_history_length())]
    readline.clear_history()
    assert items == ["plain one", "use [REDACTED:github-token]"]
