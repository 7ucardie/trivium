"""Sensitivity: a prompt only goes to a target cleared for its level."""

import pytest

from trivium import config, guard, sensitivity
from test_runtime import CFG

SENS = {
    "levels": ["public", "internal", "confidential"],
    "words": {"confidential": ["salary", "customer data"], "internal": ["roadmap"]},
    "from_guard": {"secrets": "confidential"},
}
ON = {**CFG, "sensitivity": SENS}
OPENAI = "sk-" + "proj-" + "Ab12Cd34" * 4  # made up, built from pieces so scanners skip this file


def use(prompt, target, cfg=ON, **kw):
    return sensitivity.enforce(cfg, prompt, target, **kw)


def test_off_without_a_block():
    assert use("the salary of everyone", "claude-opus", cfg=CFG) == ("claude-opus", None)


def test_public_prompt_goes_where_it_was_going():
    assert use("how do I reverse a list", "claude-opus") == ("claude-opus", None)


def test_words_set_the_level_and_match_whole_words_without_case():
    assert sensitivity.level(ON, "Summarise our ROADMAP") == 1
    assert sensitivity.level(ON, "list customer data by region") == 2
    assert sensitivity.level(ON, "a roadmapping tool, salaries") == 0


def test_guard_findings_count():
    assert sensitivity.level(ON, f"why is {OPENAI} rejected") == 2


def test_internal_prompt_is_fine_for_a_cleared_target():
    assert use("the roadmap for q3", "claude-opus") == ("claude-opus", None)


def test_confidential_prompt_is_rerouted_to_the_nearest_cleared_target():
    target, note = use("salary bands for the team", "claude-opus")
    assert target == "local" and "not cleared" in note


def test_confidential_prompt_is_blocked_when_the_local_model_cannot_answer():
    with pytest.raises(guard.Blocked, match="no target is cleared"):
        use("salary bands for the team", "claude-opus", allow_local=False)


def test_on_exceed_block():
    cfg = {**CFG, "sensitivity": {**SENS, "on_exceed": "block"}}
    with pytest.raises(guard.Blocked, match="only cleared for internal"):
        use("salary bands", "claude-opus", cfg=cfg)


def test_a_manual_pick_is_blocked_not_swapped():
    with pytest.raises(guard.Blocked):
        use("salary bands", "claude-opus", reroute=False)


def test_target_without_clearance_gets_nothing_above_the_lowest_level():
    assert use("the roadmap", "codex-5.5")[0] != "codex-5.5"


def test_config_rejects_bad_sensitivity():
    for bad in ({"levels": ["only"]}, {**SENS, "words": {"secret": ["x"]}},
                {**SENS, "from_guard": {"nope": "internal"}}, {**SENS, "on_exceed": "maybe"}):
        with pytest.raises(ValueError, match="sensitivity"):
            config.validate({**CFG, "sensitivity": bad})
    targets = {**CFG["targets"], "local": {**CFG["targets"]["local"], "clearance": "top"}}
    with pytest.raises(ValueError, match="clearance"):
        config.validate({**CFG, "sensitivity": SENS, "targets": targets})
