"""The settings window's pure model: coverage, coercion, validation, merge."""

from __future__ import annotations

import json

from mining_fixer import settings_model as sm


def _friendly_keys() -> set[str]:
    return {setting.key for group in sm.FRIENDLY_GROUPS for setting in group.settings}


def test_every_packaged_key_is_reachable_from_the_window():
    defaults = sm.packaged_defaults()
    covered = (
        _friendly_keys() | {"sentence_repair_rules"} | set(sm.ADVANCED_KEYS) | {"config_version"}
    )
    assert set(defaults) == covered


def test_every_friendly_setting_exists_in_the_packaged_defaults():
    defaults = sm.packaged_defaults()
    for key in _friendly_keys():
        assert key in defaults, key


def test_friendly_values_coerces_types_and_clamps_numbers():
    cfg = {
        "reviewer_control": 0,
        "window_days": "99",
        "preview_last_n": None,
        "deck_name": None,
        "shortcut_fix": 123,
    }
    values = sm.friendly_values(cfg)
    assert values["reviewer_control"] is False
    assert values["window_days"] == 30  # clamped to the maximum
    assert values["preview_last_n"] == 30  # bad value falls back to the packaged default
    assert values["deck_name"] == ""
    assert values["shortcut_fix"] == "123"


def test_selected_rules_keeps_known_rules_only():
    cfg = {"sentence_repair_rules": ["strip-arrows", "not-a-rule", "strip-arrows"]}
    assert sm.selected_rules(cfg) == ["strip-arrows"]
    assert sm.selected_rules({"sentence_repair_rules": "nonsense"}) == []


def test_advanced_json_round_trips_every_field_list():
    cfg = sm.packaged_defaults()
    text = sm.advanced_json(cfg)
    values, errors = sm.parse_advanced(text)
    assert errors == []
    assert values == sm.advanced_values(cfg)
    assert json.loads(text) == sm.advanced_values(cfg)


def test_parse_advanced_rejects_bad_json_unknown_keys_and_wrong_shapes():
    _, errors = sm.parse_advanced("{not json")
    assert errors and "Advanced JSON" in errors[0]
    _, errors = sm.parse_advanced('{"typo_field": []}')
    assert errors and "unknown key" in errors[0]
    _, errors = sm.parse_advanced('{"scene_fill_fields": "Sentence"}')
    assert errors and "list of strings" in errors[0]


def test_validate_accepts_the_packaged_defaults():
    cfg = sm.packaged_defaults()
    errors = sm.validate(
        sm.friendly_values(cfg),
        sm.selected_rules(cfg),
        sm.advanced_values(cfg),
    )
    assert errors == []


def test_validate_names_empty_identity_and_bad_numbers():
    friendly = sm.friendly_values(sm.packaged_defaults())
    friendly["deck_name"] = " "
    friendly["note_type_name"] = ""
    friendly["optout_tag"] = ""
    friendly["window_days"] = 0
    errors = sm.validate(friendly, [], sm.advanced_values(sm.packaged_defaults()))
    text = "\n".join(errors)
    assert "Deck name must not be empty" in text
    assert "Note type name must not be empty" in text
    assert "Optout tag must not be empty" in text
    assert "Window days must be between 1 and 30" in text


def test_build_config_preserves_unknown_keys_and_orders_rules():
    current = {"config_version": 1, "future_key": "keep me"}
    friendly = sm.friendly_values(sm.packaged_defaults())
    friendly["reviewer_control"] = False
    rules = ["strip-arrows", "flatten-div-blocks"]
    advanced = sm.advanced_values(sm.packaged_defaults())
    config = sm.build_config(current, friendly, rules, advanced)
    assert config["future_key"] == "keep me"
    assert config["config_version"] == 1
    assert config["reviewer_control"] is False
    assert config["sentence_repair_rules"] == ["flatten-div-blocks", "strip-arrows"]
    assert config["scene_fill_fields"] == advanced["scene_fill_fields"]


def test_rule_labels_cover_every_repair_rule():
    assert {key for key, _label in sm.RULE_LABELS} == set(sm.REPAIR_RULES)
