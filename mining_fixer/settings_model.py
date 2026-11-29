"""Pure model for the settings window.

The dialog is a thin Qt view over the add-on's existing ``config.json`` keys:
this module owns the groups, labels, default values, validation and the merge
back into the config. It stays pure (QUALITY Q-S1), so the rules are testable
without Anki or Qt.

The friendly form covers every behaviour switch and the scope values. The six
field-name lists stay in an **Advanced** JSON box: they are structural and only
an advanced user should edit them, but they must remain reachable without
opening Anki's raw config editor.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .normalize import REPAIR_RULES

CONFIG_FILE = Path(__file__).with_name("config.json")


@dataclass(frozen=True)
class Setting:
    """One friendly control."""

    key: str
    label: str
    help: str
    kind: str = "bool"  # "bool" | "int" | "str"
    minimum: int = 0
    maximum: int = 0


@dataclass(frozen=True)
class Group:
    """A titled block in the form."""

    title: str
    settings: tuple[Setting, ...]


FRIENDLY_GROUPS: tuple[Group, ...] = (
    Group(
        "Reviewer",
        (
            Setting(
                "reviewer_control",
                "Show the fix control on the back of a card",
                "A small control appears on the answer side only when the add-on "
                "has something to fix. Clean cards show nothing.",
            ),
            Setting(
                "shortcut_fix",
                "Batch-fix shortcut",
                "Keyboard shortcut for the Browser batch fix and the Reviewer "
                "fix-current-card action. Leave blank to disable. Restart Anki "
                "after changing it.",
                kind="str",
            ),
        ),
    ),
    Group(
        "Fixing",
        (
            Setting(
                "fix_neighbours",
                "Also fix the other cards mined from the same subtitle line",
                "Selecting one card also targets its same-scene siblings. The "
                "preview always lists every added card before you apply.",
            ),
            Setting(
                "batch_expand_sentence",
                "Complete fragments from the full scene sentence",
                "Replace a mined subtitle fragment with its source card's full "
                "scene sentence. The fragment stays in cloze-*.",
            ),
            Setting(
                "batch_replace_source",
                "Replace the asbplayer Source with the timestamped source",
                "Swap the blob URL for the source card's timestamped Source. The "
                "old URL stays in the run log.",
            ),
            Setting(
                "batch_scene_propagation",
                "Fill scene fields from siblings",
                "Fill Sentence Audio, Picture, Sentence (furigana) and Translation "
                "from the scene source.",
            ),
            Setting(
                "batch_repair_sentence",
                "Repair subtitle noise",
                "Apply the sentence-repair rules below: arrows, speaker lines, "
                "inline readings and formatting noise.",
            ),
            Setting(
                "batch_regenerate_furigana",
                "Regenerate Sentence (furigana)",
                "Rebuild the ruby through the installed Japanese Support add-on, "
                "from the sentence the run leaves behind.",
            ),
            Setting(
                "batch_repair_expression",
                "Complete a kana Expression from its own furigana",
                "Rewrite a surface-form Expression to the kanji form its furigana "
                "records, only when that is a strict kanji completion.",
            ),
            Setting(
                "batch_bold_inflected",
                "Bold an inflected form",
                "When the sentence spells the word differently (読む → 読め), bold "
                "the unambiguous inflected occurrence.",
            ),
            Setting(
                "batch_strip_inline_readings",
                "Move inline subtitle readings into the ruby",
                "Strip a show-specific reading such as 本町(ほんちゅう) from the "
                "sentence and use it to override the generated ruby.",
            ),
        ),
    ),
    Group(
        "Preview",
        (
            Setting(
                "preview_last_n",
                "Notes in the Tools preview",
                "How many of the newest notes the Tools → preview action targets.",
                kind="int",
                minimum=1,
                maximum=500,
            ),
            Setting(
                "translation_autocheck",
                "Auto-check Translation fills",
                "Translation rows arrive checked by default in the preview.",
            ),
            Setting(
                "notes_autocheck",
                "Auto-check Notes fills",
                "Notes and context rows arrive checked by default. Off is the shipped default.",
            ),
            Setting(
                "replaces_autocheck",
                "Auto-check approved replacements",
                "Non-empty Source/Sentence replacements arrive checked. The "
                "preview still shows the exact old → new value.",
            ),
        ),
    ),
    Group(
        "Matching",
        (
            Setting(
                "deck_name",
                "Deck to fix",
                "The deck whose notes are targets and scene/word sources.",
                kind="str",
            ),
            Setting(
                "note_type_name",
                "Note type to fix",
                "Only notes of this note type are targeted.",
                kind="str",
            ),
            Setting(
                "window_days",
                "Scene matching window (days)",
                "How far apart two cards may be mined and still be considered the "
                "same scene. Capped by the add-on's maximum window.",
                kind="int",
                minimum=1,
                maximum=30,
            ),
            Setting(
                "scene_auto_gap_hours",
                "Session gap (hours)",
                "Source cards closer together than this are treated as one mining session.",
                kind="int",
                minimum=1,
                maximum=72,
            ),
            Setting(
                "min_sentence_len",
                "Minimum sentence length",
                "Fragments shorter than this are not used for scene matching.",
                kind="int",
                minimum=1,
                maximum=50,
            ),
        ),
    ),
    Group(
        "Tags",
        (
            Setting(
                "optout_tag",
                "Opt-out tag",
                "A card carrying this tag is never fixed automatically. The add-on "
                "never removes it.",
                kind="str",
            ),
            Setting(
                "applied_tag",
                "Finished tag",
                "Written only when an Apply ends with nothing left to do for the "
                "card. It is a hint, not a reason to skip planning.",
                kind="str",
            ),
        ),
    ),
)

RULE_LABELS: tuple[tuple[str, str], ...] = (
    ("flatten-div-blocks", "Flatten <div> block wrappers to line breaks"),
    ("strip-arrows", "Remove continuation arrows (➡ / →) at line tails"),
    ("join-speaker-lines", "Join a short speaker tag to its line"),
    ("strip-dash", "Remove the stray horizontal bar (―)"),
    ("strip-nbsp", "Remove &nbsp; / non-breaking spaces"),
    ("normalize-parens", "Rewrite speaker parentheses to Japanese style"),
    ("strip-inline-readings", "Move inline readings into the ruby"),
)

ADVANCED_KEYS: tuple[str, ...] = (
    "scene_fill_fields",
    "scene_replace_fields",
    "scene_optin_fields",
    "word_fill_fields",
    "never_copy_fields",
    "definition_fields",
)

_INT_RANGES = {
    setting.key: (setting.minimum, setting.maximum)
    for group in FRIENDLY_GROUPS
    for setting in group.settings
    if setting.kind == "int"
}

_STR_KEYS = {
    setting.key for group in FRIENDLY_GROUPS for setting in group.settings if setting.kind == "str"
}

_BOOL_KEYS = {
    setting.key for group in FRIENDLY_GROUPS for setting in group.settings if setting.kind == "bool"
}


def packaged_defaults() -> dict:
    """The shipped ``config.json`` values (never the user's overrides)."""
    try:
        return dict(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    except Exception:
        return {}


def friendly_values(cfg: dict) -> dict:
    """Only the form's keys, coerced to their widget types."""
    defaults = packaged_defaults()
    values: dict = {}
    for key in _BOOL_KEYS:
        values[key] = bool(cfg.get(key, defaults.get(key, False)))
    for key in _INT_RANGES:
        minimum, maximum = _INT_RANGES[key]
        try:
            value = int(cfg.get(key, defaults.get(key, minimum)))
        except (TypeError, ValueError):
            value = int(defaults.get(key, minimum) or minimum)
        values[key] = min(max(value, minimum), maximum)
    for key in _STR_KEYS:
        values[key] = str(cfg.get(key, defaults.get(key, "")) or "")
    return values


def selected_rules(cfg: dict) -> list[str]:
    """The configured sentence-repair rules, restricted to known rules."""
    raw = cfg.get("sentence_repair_rules", packaged_defaults().get("sentence_repair_rules", []))
    if not isinstance(raw, (list, tuple)):
        return []
    known = set(REPAIR_RULES)
    return list(dict.fromkeys(str(rule) for rule in raw if str(rule) in known))


def advanced_values(cfg: dict) -> dict:
    """The unexposed field-name lists, as JSON-ready lists of strings."""
    defaults = packaged_defaults()
    out: dict = {}
    for key in ADVANCED_KEYS:
        raw = cfg.get(key, defaults.get(key, []))
        if isinstance(raw, (list, tuple)):
            out[key] = [str(value) for value in raw]
        else:
            out[key] = []
    return out


def advanced_json(cfg: dict) -> str:
    return json.dumps(advanced_values(cfg), ensure_ascii=False, indent=2)


def parse_advanced(text: str) -> tuple[dict | None, list[str]]:
    """Parse the Advanced box; ``(values, errors)``."""
    try:
        data = json.loads(text or "{}")
    except json.JSONDecodeError as exc:
        return None, [f"Advanced JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})."]
    if not isinstance(data, dict):
        return None, ["Advanced JSON must be an object."]
    unknown = sorted(set(data) - set(ADVANCED_KEYS))
    if unknown:
        return None, [f"Advanced JSON: unknown key(s): {', '.join(unknown)}."]
    values: dict = {}
    for key in ADVANCED_KEYS:
        raw = data.get(key, [])
        if not isinstance(raw, list) or not all(isinstance(value, str) for value in raw):
            return None, [f"Advanced JSON: “{key}” must be a list of strings."]
        values[key] = list(raw)
    return values, []


def validate(friendly: dict, rules: list[str], advanced: dict) -> list[str]:
    """Human-readable errors; an empty list means the form can be saved."""
    errors: list[str] = []
    for key in ("deck_name", "note_type_name"):
        if not str(friendly.get(key, "") or "").strip():
            errors.append(f"{key.replace('_', ' ').capitalize()} must not be empty.")
    for key in ("optout_tag", "applied_tag"):
        if not str(friendly.get(key, "") or "").strip():
            errors.append(f"{key.replace('_', ' ').capitalize()} must not be empty.")
    for key, (minimum, maximum) in _INT_RANGES.items():
        try:
            value = int(friendly.get(key, minimum))
        except (TypeError, ValueError):
            errors.append(f"{key.replace('_', ' ').capitalize()} must be a number.")
            continue
        if not minimum <= value <= maximum:
            errors.append(
                f"{key.replace('_', ' ').capitalize()} must be between {minimum} and {maximum}."
            )
    unknown_rules = sorted(set(rules) - set(REPAIR_RULES))
    if unknown_rules:
        errors.append(f"Unknown sentence-repair rule(s): {', '.join(unknown_rules)}.")
    for key in ADVANCED_KEYS:
        value = advanced.get(key)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            errors.append(f"Advanced field “{key}” must be a list of strings.")
    return errors


def build_config(current: dict, friendly: dict, rules: list[str], advanced: dict) -> dict:
    """Merge the form over the live config, preserving unknown keys."""
    config = dict(current)
    for key in _BOOL_KEYS:
        config[key] = bool(friendly.get(key, False))
    for key in _INT_RANGES:
        config[key] = int(friendly.get(key, _INT_RANGES[key][0]))
    for key in _STR_KEYS:
        config[key] = str(friendly.get(key, "") or "")
    config["sentence_repair_rules"] = [rule for rule in REPAIR_RULES if rule in set(rules)]
    for key in ADVANCED_KEYS:
        config[key] = list(advanced.get(key, []))
    return config
