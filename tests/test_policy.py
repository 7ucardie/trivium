import pytest

from trivium import config, launch, policy, state

CFG = config.load(config.config_path())


def answers(kind, difficulty, tools, p=0.9):
    return {"kind": {"choice": kind, "p": p}, "difficulty": {"choice": difficulty, "p": p},
            "tools": {"choice": tools, "p": p}}


@pytest.mark.parametrize("labels, target", [
    (("quick_answer", "trivial", "none"), "local"),
    (("writing", "trivial", "none"), "local"),
    (("debugging", "trivial", "none"), "claude-haiku"),
    (("code_change", "moderate", "workspace"), "codex-sol"),
    (("code_change", "trivial", "workspace"), "codex-sol"),
    (("code_change", "hard", "workspace"), "codex-astra"),
    (("design", "hard", "none"), "claude-opus"),  # Fable is in no rule; ask --to claude-fable
    (("debugging", "hard", "workspace"), "claude-opus"),
    (("review", "trivial", "workspace"), "claude-haiku"),
    (("review", "moderate", "workspace"), "claude-sonnet"),
])
def test_bundled_rules(labels, target):
    assert policy.decide(CFG, answers(*labels)).target == target


def test_low_confidence_falls_back():
    a = answers("code_change", "hard", "workspace")
    a["difficulty"]["p"] = 0.3
    floors = {**CFG, "min_confidence": {"difficulty": 0.45}}  # the shipped config has no floors
    assert policy.decide(CFG, a).target == "codex-astra"
    d = policy.decide(floors, a)
    assert d.target == CFG["fallback"] and d.unsure == ["difficulty"]


def test_summarize_picks_argmax():
    s = policy.summarize({"tools": {"none": 0.2, "workspace": 0.8}})
    assert s["tools"]["choice"] == "workspace" and s["tools"]["p"] == 0.8


@pytest.mark.parametrize("target, vendor, expect", [
    ("codex-sol", "claude", "claude-sonnet"),
    ("claude-opus", "codex", "codex-astra"),
    ("claude-fable", "codex", "codex-astra-max"),
    ("local", "claude", "claude-haiku"),
    ("claude-haiku", "claude", "claude-haiku"),
])
def test_via_keeps_tier(target, vendor, expect):
    assert policy.via(CFG, target, vendor) == expect


@pytest.mark.parametrize("name, expect", [
    ("opus", "claude-opus"), ("sol", "codex-sol"), ("gpt-6-luna", "codex-luna"), ("local", "local"),
])
def test_resolve_to(name, expect):
    assert policy.resolve_to(CFG, name) == expect


def test_resolve_to_unknown():
    with pytest.raises(ValueError):
        policy.resolve_to(CFG, "gpt-2")


def test_launch_argv():
    t = CFG["targets"]
    assert launch.argv(t["claude-opus"], "hi", one_shot=True, guarded=[]) == ["claude", "--model", t["claude-opus"]["model"], "-p", "hi"]
    assert launch.argv(t["codex-sol"], "hi", one_shot=False, guarded=[]) == [
        "codex", "-m", "gpt-6-sol", "-c", 'model_reasoning_effort="high"', "hi"]
    assert launch.argv(t["codex-luna"], "hi", one_shot=True, guarded=[])[:2] == ["codex", "exec"]


def test_state_clip_keeps_head_and_tail():
    text = "HEAD " + "x" * 5000 + " TAIL"
    clipped = state.clip(text, 1000)
    assert clipped.startswith("HEAD") and clipped.endswith("TAIL") and len(clipped) < 1100


def test_state_context_in_words():
    assert "inside the code repository 'trivium'" in state.build("hi", "trivium", 100)["context"]
    assert "outside any code repository" in state.build("hi", None, 100)["context"]


def test_config_rejects_unknown_option():
    bad = {**CFG, "rules": [{"when": {"kind": "poetry"}, "to": "local"}]}
    with pytest.raises(ValueError, match="no option"):
        config.validate(bad)


def test_option_weights_shift_the_choice():
    raw = {"difficulty": {"trivial": 0.5, "moderate": 0.3, "hard": 0.2}}
    assert policy.summarize(raw)["difficulty"]["choice"] == "trivial"
    weighted = policy.summarize(raw, weights={"difficulty": {"moderate": 3, "hard": 2}})
    assert weighted["difficulty"]["choice"] == "moderate"
    assert sum(weighted["difficulty"]["probabilities"].values()) == pytest.approx(1.0)


def test_config_rejects_bad_weights():
    with pytest.raises(ValueError, match="option_weights"):
        config.validate({**CFG, "option_weights": {"difficulty": {"epic": 2}}})


def test_update_models_picks_the_newest_of_the_same_family():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "update_models", Path(__file__).parent.parent / "scripts" / "update_models.py")
    um = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(um)
    available = ["claude-haiku-4-5-20251001", "claude-haiku-5-5", "claude-haiku-6", "claude-opus-5-5",
                 "claude-opus-5-5-fast", "claude-opus-10-1-20270101", "claude-sonnet-4-6", "claude-mythos-9"]
    assert um.newest("claude-haiku-4-5", available) == "claude-haiku-6"
    assert um.newest("claude-opus-5-5", available) == "claude-opus-10-1"   # 10 > 5, and no date suffix
    assert um.newest("claude-sonnet-5-5", available) == "claude-sonnet-5-5"  # never back to an older one
    assert um.newest("claude-fable-5-2", available) == "claude-fable-5-2"    # another family is not a successor
    assert um.newest("my-proxy-model", available) == "my-proxy-model"
    text = ("  local: {vendor: local, tier: local, model: Qwen/Qwen3.5-4B}\n"
            "  claude-haiku:   {vendor: claude, tier: fast,     model: claude-haiku-4-5}\n"
            "  codex-sol: {vendor: codex, tier: mid, model: gpt-6-sol, effort: high}\n")
    new, changes = um.update(text, available)
    assert changes == ["claude-haiku-4-5 -> claude-haiku-6"]
    assert new == text.replace("claude-haiku-4-5}", "claude-haiku-6}")
    # The shipped config is one this script can read: every Claude target is found.
    shipped = um.CONFIG.read_text(encoding="utf-8")
    assert len(um.TARGET.findall(shipped)) == 4


def test_check_candidates_reports_only_unmeasured_router_sized_models():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "check_candidates", Path(__file__).parent.parent / "scripts" / "check_candidates.py")
    cc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cc)
    qwen = dict(cc.SOURCES)["Qwen"]
    listing = [{"id": i, "createdAt": "2027-01-02T00:00:00Z"} for i in (
        "Qwen/Qwen3.8-4B",          # new and small: report
        "Qwen/Qwen3.5-4B",          # measured
        "Qwen/Qwen3.8-27B",         # too big for a CPU router
        "Qwen/Qwen3.8-0.8B",        # too small
        "Qwen/Qwen3.8-4B-Base",     # not a chat model
        "Qwen/Qwen-Drive-1.0-4B",   # another product line
        "Qwen/SAE-Res-Qwen3.5-9B-Base-W64K-L0_100",
    )]
    assert cc.new_models("Qwen", qwen, listing) == [
        "- [Qwen/Qwen3.8-4B](https://huggingface.co/Qwen/Qwen3.8-4B), published 2027-01-02"]
    h2o = [{"id": "h2oai/h2o-lightning-e4b"}, {"id": "h2oai/h2o-lightning-31b"}, {"id": "h2oai/h2o-lightning-4b"}]
    assert [line.split("]")[0] for line in cc.new_models("h2oai", dict(cc.SOURCES)["h2oai"], h2o)] == [
        "- [h2oai/h2o-lightning-e4b"]
    assert cc.moved("semif", "1f2dea3e", "1f2dea3e25379f9d", "link") == []   # a short and a full hash of one commit
    assert "`23cf1f39fc95`" in cc.moved("semif", "1f2dea3e2537", "23cf1f39fc9534fe", "link")[0]
    assert cc.newer("0.3.35", "0.3.38") and cc.newer("0.4", "0.5.6") and not cc.newer("0.3.35", "0.3.9")
