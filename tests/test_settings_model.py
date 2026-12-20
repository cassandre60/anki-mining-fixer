"""The settings registry: coverage, coercion, validation, merge."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError

import pytest

from mining_fixer import settings_model as sm
from mining_fixer.normalize import REPAIR_RULES


def test_setting_and_group_value_objects_are_frozen():
    values = [
        (sm.Setting("k", "K", "h"), "key"),
        (sm.Group("G", ()), "title"),
    ]
    for value, attribute in values:
        with pytest.raises(FrozenInstanceError):
            setattr(value, attribute, None)


def test_every_packaged_key_is_reachable_from_the_window():
    covered = sm.friendly_keys() | set(sm.ADVANCED_KEYS) | {"config_version"}
    assert set(sm.packaged_defaults()) == covered


def test_every_friendly_setting_exists_in_the_packaged_defaults():
    defaults = sm.packaged_defaults()
    for setting in sm.iter_settings():
        assert setting.key in defaults, setting.key


def test_every_setting_kind_is_supported():
    assert {setting.kind for setting in sm.iter_settings()} <= sm.SUPPORTED_KINDS
    assert {"bool", "int", "str", "choice", "multi"} == sm.SUPPORTED_KINDS


def test_settings_have_unique_keys():
    keys = [setting.key for setting in sm.iter_settings()]
    assert len(keys) == len(set(keys))


def test_choice_and_multi_settings_have_choices_and_valid_defaults():
    defaults = sm.packaged_defaults()
    for setting in sm.iter_settings():
        if setting.kind == "int":
            assert setting.minimum <= setting.maximum, setting.key
        if setting.kind not in {"choice", "multi"}:
            continue
        assert setting.choices, setting.key
        allowed = {value for value, _label in setting.choices}
        default = defaults[setting.key]
        if setting.kind == "multi":
            assert isinstance(default, list) and set(default) <= allowed, setting.key
        else:
            assert default in allowed, setting.key


def test_required_settings_are_declared():
    assert {setting.key for setting in sm.iter_settings() if setting.required} == {
        "deck_name",
        "note_type_name",
        "optout_tag",
        "applied_tag",
    }


def test_coerce_value_bool_int_str():
    reviewer = sm.setting_for("reviewer_control")
    assert reviewer is not None and sm.coerce_value(reviewer, 0) is False
    window = sm.setting_for("window_days")
    assert window is not None
    assert sm.coerce_value(window, "99") == 30  # clamped
    assert sm.coerce_value(window, None, 3) == 3  # default
    deck = sm.setting_for("deck_name")
    assert deck is not None and sm.coerce_value(deck, None) == ""


def test_coerce_value_choice_and_multi():
    choice = sm.Setting("x", "X", "h", kind="choice", choices=(("a", "A"), ("b", "B")))
    assert sm.coerce_value(choice, "b", "a") == "b"
    assert sm.coerce_value(choice, "z", "a") == "a"
    # The fallback is itself validated against the choices, not just picked.
    assert sm.coerce_value(choice, "z", "b") == "b"
    assert sm.coerce_value(choice, "z", "nonsense") == "a"
    multi = sm.Setting("y", "Y", "h", kind="multi", choices=(("a", "A"), ("b", "B")))
    assert sm.coerce_value(multi, ["b", "a", "b"], []) == ["a", "b"]
    assert sm.coerce_value(multi, "nonsense", []) == []


def test_unsupported_kind_raises():
    bad = sm.Setting("z", "Z", "h", kind="float")
    with pytest.raises(ValueError, match="unsupported setting kind"):
        sm.coerce_value(bad, 1)


def test_friendly_values_coerces_and_clamps_numbers():
    cfg = {
        "reviewer_control": 0,
        "window_days": "99",
        "preview_last_n": None,
        "deck_name": None,
        "shortcut_fix": 123,
        "sentence_repair_rules": ["strip-arrows", "not-a-rule", "strip-arrows"],
    }
    values = sm.friendly_values(cfg)
    assert values["reviewer_control"] is False
    assert values["window_days"] == 30  # clamped to the maximum
    assert values["preview_last_n"] == 30  # bad value falls back to the default
    assert values["deck_name"] == ""
    assert values["shortcut_fix"] == "123"
    assert values["sentence_repair_rules"] == ["strip-arrows"]


def test_advanced_json_round_trips_every_field_list():
    cfg = sm.packaged_defaults()
    text = sm.advanced_json(cfg)
    values, errors = sm.parse_advanced(text)
    assert errors == []
    assert values == sm.advanced_values(cfg)
    assert json.loads(text) == sm.advanced_values(cfg)


def test_advanced_json_keeps_literal_unicode():
    cfg = {**sm.packaged_defaults(), "scene_fill_fields": ["日本語"]}
    assert "日本語" in sm.advanced_json(cfg)


def test_parse_advanced_rejects_bad_json_unknown_keys_and_wrong_shapes():
    _, errors = sm.parse_advanced("{not json")
    assert errors and "Advanced JSON" in errors[0]
    _, errors = sm.parse_advanced('{"typo_field": []}')
    assert errors and "unknown key" in errors[0]
    _, errors = sm.parse_advanced('{"scene_fill_fields": "Sentence"}')
    assert errors and "list of strings" in errors[0]


def test_validate_accepts_the_packaged_defaults():
    cfg = sm.packaged_defaults()
    assert sm.validate(sm.friendly_values(cfg), sm.advanced_values(cfg)) == []


def test_validate_names_required_and_out_of_range_values():
    defaults = sm.packaged_defaults()
    friendly = sm.friendly_values(defaults)
    friendly["deck_name"] = " "
    friendly["note_type_name"] = ""
    friendly["optout_tag"] = ""
    friendly["window_days"] = 0
    errors = sm.validate(friendly, sm.advanced_values(defaults))
    text = "\n".join(errors)
    assert "Deck to fix must not be empty" in text
    assert "Note type to fix must not be empty" in text
    assert "Opt-out tag must not be empty" in text
    assert "Scene matching window (days) must be between 1 and 30" in text


def test_validate_accepts_inclusive_int_boundaries():
    defaults = sm.packaged_defaults()
    friendly = sm.friendly_values(defaults)
    for value in (1, 30):
        friendly["window_days"] = value
        assert sm.validate(friendly, sm.advanced_values(defaults)) == []


def test_validate_accepts_a_valid_choice_setting(monkeypatch):
    choice = sm.Setting("x", "X", "h", kind="choice", choices=(("a", "A"), ("b", "B")))
    monkeypatch.setattr(sm, "iter_settings", lambda: (choice,))
    advanced = sm.advanced_values(sm.packaged_defaults())
    assert sm.validate({"x": "a"}, advanced) == []


def test_validate_rejects_non_list_or_non_string_advanced_values():
    defaults = sm.packaged_defaults()
    friendly = sm.friendly_values(defaults)
    for bad in ("Sentence", [1]):
        advanced = sm.advanced_values(defaults)
        advanced["scene_fill_fields"] = bad
        errors = sm.validate(friendly, advanced)
        assert any("Advanced field" in error for error in errors), bad


def test_validate_rejects_unknown_multi_choice():
    defaults = sm.packaged_defaults()
    friendly = sm.friendly_values(defaults)
    friendly["sentence_repair_rules"] = ["not-a-rule"]
    errors = sm.validate(friendly, sm.advanced_values(defaults))
    assert errors and "unknown choice" in errors[0]


def test_build_config_preserves_unknown_keys_and_orders_rules():
    current = {"config_version": 1, "future_key": "keep me"}
    defaults = sm.packaged_defaults()
    friendly = sm.friendly_values(defaults)
    friendly["reviewer_control"] = False
    friendly["sentence_repair_rules"] = ["strip-arrows", "flatten-div-blocks"]
    advanced = sm.advanced_values(defaults)
    config = sm.build_config(current, friendly, advanced)
    assert config["future_key"] == "keep me"
    assert config["config_version"] == 1
    assert config["reviewer_control"] is False
    assert config["sentence_repair_rules"] == ["flatten-div-blocks", "strip-arrows"]
    assert config["scene_fill_fields"] == advanced["scene_fill_fields"]


def test_rule_labels_cover_every_repair_rule():
    assert {key for key, _label in sm.RULE_LABELS} == set(REPAIR_RULES)


def test_every_fix_dimension_ships_enabled():
    # Owner decision (automatic mode): the only user wants one click, with
    # every dimension on. A new dimension must ship enabled, not opt-in.
    defaults = sm.packaged_defaults()
    for key in (
        "reviewer_control",
        "fix_neighbours",
        "batch_expand_sentence",
        "batch_replace_source",
        "batch_scene_propagation",
        "batch_repair_sentence",
        "batch_regenerate_furigana",
        "batch_repair_expression",
        "batch_copy_definition",
        "batch_bold_inflected",
        "batch_strip_inline_readings",
        "translation_autocheck",
        "notes_autocheck",
        "replaces_autocheck",
    ):
        assert defaults.get(key) is True, f"{key} must ship enabled"


def test_every_repair_rule_ships_enabled():
    # The shipped rule list is every rule the code knows: a new rule must not
    # require the user to tick it.
    assert set(sm.packaged_defaults()["sentence_repair_rules"]) == set(REPAIR_RULES)
