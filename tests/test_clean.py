"""`ask clean`: the decision log of older versions, cleaned with the guard settings of now."""

import json
import os
import stat

import pytest

from trivium import clean, cli, config, log
from test_runtime import CFG

KEY = "sk-" + "proj-" + "Ab12Cd34" * 4  # made up, built from pieces so scanners skip this file
IBAN = "NL91 ABNA 0417 1643 00"


def write(path, *records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.fixture
def old(tmp_path):
    path = tmp_path / "decisions.jsonl"
    write(path, {"id": "a", "type": "decision", "prompt": f"why is {KEY} rejected", "scores": {"kind": {"x": 1}}},
          {"id": "b", "type": "decision", "prompt": "één gewone vraag"},
          {"id": "c", "type": "feedback", "decision": "a", "verdict": "bad", "note": f"it had {KEY}"})
    os.chmod(path, 0o644)
    return path


def test_counting_changes_nothing(old):
    before = old.read_bytes()
    assert clean.clean(CFG, old) == {"records": 3, "redacted": 2, "emptied": 0, "unreadable": 0}
    assert old.read_bytes() == before


def test_write_redacts_and_keeps_the_rest(old):
    untouched = old.read_bytes().splitlines()[1]
    clean.clean(CFG, old, write=True)
    a, b, c = read(old)
    assert KEY not in old.read_text()
    assert a["prompt"] == "why is [REDACTED:openai-key] rejected" and a["scores"] == {"kind": {"x": 1}}
    assert "[REDACTED:openai-key]" in c["note"] and c["verdict"] == "bad"
    assert old.read_bytes().splitlines()[1] == untouched
    assert [p.name for p in old.parent.iterdir()] == [old.name]  # no copy with the old text
    if os.name != "nt":
        assert stat.S_IMODE(old.stat().st_mode) == 0o600
    assert clean.clean(CFG, old)["redacted"] == 0  # a second time finds nothing


def test_follows_the_settings_of_now(tmp_path):
    path = tmp_path / "log"
    write(path, {"type": "decision", "prompt": f"pay {IBAN}"})
    for action, kept in (("warn", f"pay {IBAN}"), ("local", "pay [REDACTED:iban]"), ("block", "")):
        write(path, {"type": "decision", "prompt": f"pay {IBAN}"})
        clean.clean({**CFG, "guard": {"personal": action}}, path, write=True)
        assert read(path)[0]["prompt"] == kept


def test_sensitive_folder_loses_its_text(tmp_path):
    secret = tmp_path / "customers"
    (secret / "sub").mkdir(parents=True)
    path = tmp_path / "log"
    write(path, {"type": "decision", "prompt": "about our client", "cwd": str(secret / "sub")},
          {"type": "decision", "prompt": "something else", "cwd": str(tmp_path)})
    cfg = {**CFG, "sensitivity": {"paths": [{"path": str(secret)}]}}
    assert clean.clean(cfg, path, write=True)["emptied"] == 1
    assert [r["prompt"] for r in read(path)] == ["", "something else"]


def test_unreadable_lines_go(old):
    with open(old, "a") as f:
        f.write('{"type": "decision", "prompt": "' + KEY)
    assert clean.clean(CFG, old, write=True)["unreadable"] == 1
    assert len(read(old)) == 3 and KEY not in old.read_text()


@pytest.mark.skipif(os.name == "nt", reason="Windows refuses instead")
def test_a_decision_logged_meanwhile_is_kept_and_cleaned(old, monkeypatch):
    replace = os.replace

    def late(src, dst):
        with open(old, "a") as f:
            f.write(json.dumps({"id": "late", "type": "decision", "prompt": KEY}) + "\n")
        replace(src, dst)

    monkeypatch.setattr(clean.os, "replace", late)
    clean.clean(CFG, old, write=True)
    assert read(old)[-1] == {"id": "late", "type": "decision", "prompt": "[REDACTED:openai-key]"}


def test_a_failed_write_leaves_the_log(old, monkeypatch):
    before = old.read_bytes()

    def fail(*a):
        raise OSError("disk full")

    monkeypatch.setattr(clean.os, "replace", fail)
    with pytest.raises(OSError):
        clean.clean(CFG, old, write=True)
    assert old.read_bytes() == before and [p.name for p in old.parent.iterdir()] == [old.name]


def test_command(old, monkeypatch, capsys):
    monkeypatch.setattr(log, "LOG", old)
    monkeypatch.setattr(config, "load", lambda: CFG)
    assert cli.cmd_clean([]) == 0 and "Nothing changed yet" in capsys.readouterr().out
    assert KEY in old.read_text()
    assert cli.cmd_clean(["--write"]) == 0 and KEY not in old.read_text()
    assert KEY not in capsys.readouterr().out
    monkeypatch.setattr(log, "LOG", old.with_name("none"))
    assert cli.cmd_clean([]) == 1
