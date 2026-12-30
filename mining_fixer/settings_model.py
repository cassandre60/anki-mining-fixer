"""Pure model for the settings window — the add-on's settings registry.

The dialog is a thin Qt view over this registry and the add-on's existing
``config.json`` keys. This module owns the groups, labels, packaged defaults,
coercion, validation and the merge; it stays pure (QUALITY Q-S1).

**Adding a user-facing setting** (the contract future features follow):

1. Add the key and its default to ``config.json``.
2. Add a ``Setting(...)`` to a :data:`FRIENDLY_GROUPS` group — or, for a
   structural field-name list, add the key to :data:`ADVANCED_KEYS` — with the
   matching ``kind`` (``bool``/``int``/``str``/``choice``/``multi``),
   ``required``/``minimum``/``maximum``/``choices`` as needed.
3. ``tests/test_settings_model.py`` fails until the key is registered
   (``test_every_packaged_key_is_reachable_from_the_window``), so no config key
   can silently miss its control.
4. The dialog renders every kind generically. A genuinely new widget kind needs
   a ``settings_dialog.py`` branch *and* an entry in :data:`SUPPORTED_KINDS`;
   the supported-kind test fails until both exist.

Not every key deserves a control: register one only when changing it is a
meaningful user choice. Internal constants stay out; structural lists stay in
the Advanced JSON box.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

CONFIG_FILE = Path(__file__).with_name("config.json")

#: Every kind the dialog can render. Adding to this set without a dialog branch
#: (or the reverse) is a defect the settings-model test catches.
SUPPORTED_KINDS = frozenset({"bool", "int", "str", "choice", "multi"})


@dataclass(frozen=True)
class Setting:
    """One friendly control."""

    key: str
    label: str
    help: str
    kind: str = "bool"
    minimum: int = 0
    maximum: int = 0
    choices: tuple[tuple[str, str], ...] = ()
    required: bool = False


@dataclass(frozen=True)
class Group:
    """A titled block in the form."""

    title: str
    settings: tuple[Setting, ...]


RULE_LABELS: tuple[tuple[str, str], ...] = (
    ("flatten-div-blocks", "Flatten <div> block wrappers to line breaks"),
    ("strip-arrows", "Remove continuation arrows (➡ / →) at line tails"),
    ("join-speaker-lines", "Join a short speaker tag to its line"),
    ("strip-dash", "Remove the stray horizontal bar (―)"),
    ("strip-dash-variants", "Remove line-tail em/en dashes (— / – / ─)"),
    ("strip-nbsp", "Remove &nbsp; / non-breaking spaces"),
    ("normalize-parens", "Rewrite speaker parentheses to Japanese style"),
    ("strip-inline-readings", "Move inline readings into the ruby"),
)

FRIENDLY_GROUPS: tuple[Group, ...] = (
    Group(
        "Reviewer",
        (
            Setting(
                "reviewer_control",
                "Show the fix control on the back of a card",
                "The back runs a fast check of this card and its same-line "
                "neighbours and shows a fix button only when something needs "
                "repair; nothing else runs in the background.",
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
                "batch_copy_definition",
                "Fill an empty Definition from the newest duplicate",
                "When a card's plain Definition is empty, copy it from the most "
                "recent card mined for the same word. Extended definition is "
                "never copied.",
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
        "Sentence repair",
        (
            Setting(
                "sentence_repair_rules",
                "Rules to apply",
                "Only the selected noise classes are rewritten; every other "
                "character, line break and spacing stays as mined.",
                kind="multi",
                choices=RULE_LABELS,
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
                "Auto-check optional scene fields",
                "Any extra scene fields configured in Advanced arrive checked. "
                "None are configured out of the box.",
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
                required=True,
            ),
            Setting(
                "note_type_name",
                "Note type to fix",
                "Only notes of this note type are targeted.",
                kind="str",
                required=True,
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
                required=True,
            ),
            Setting(
                "applied_tag",
                "Finished tag",
                "Written only when an Apply ends with nothing left to do for the "
                "card. It is a hint, not a reason to skip planning.",
                kind="str",
                required=True,
            ),
        ),
    ),
)

ADVANCED_KEYS: tuple[str, ...] = (
    "scene_fill_fields",
    "scene_replace_fields",
    "scene_optin_fields",
    "word_fill_fields",
    "never_copy_fields",
    "definition_fields",
)


def iter_settings():
    for group in FRIENDLY_GROUPS:
        yield from group.settings


def setting_for(key: str) -> Setting | None:
    return next((setting for setting in iter_settings() if setting.key == key), None)


def friendly_keys() -> set[str]:
    return {setting.key for setting in iter_settings()}


def packaged_defaults() -> dict:
    """The shipped ``config.json`` values (never the user's overrides)."""
    try:
        return dict(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    except Exception:
        return {}


def coerce_value(setting: Setting, value, default=None):
    """Coerce one raw config value to the widget's type and safe range."""
    if setting.kind == "bool":
        return bool(value)
    if setting.kind == "int":
        try:
            number = int(str(value))
        except (TypeError, ValueError):
            try:
                number = int(str(default))
            except (TypeError, ValueError):
                number = setting.minimum
        return min(max(number, setting.minimum), setting.maximum)
    if setting.kind == "str":
        return str(value or "")
    if setting.kind == "choice":
        allowed = {choice for choice, _label in setting.choices}
        text = str(value if value is not None else (default if default is not None else ""))
        if text in allowed:
            return text
        fallback = str(default) if default is not None else ""
        if fallback in allowed:
            return fallback
        return setting.choices[0][0] if setting.choices else ""
    if setting.kind == "multi":
        raw = value if isinstance(value, (list, tuple, set)) else []
        selected = {str(item) for item in raw}
        return [choice for choice, _label in setting.choices if choice in selected]
    raise ValueError(f"unsupported setting kind: {setting.kind!r}")


def friendly_values(cfg: dict) -> dict:
    """Only the form's keys, coerced to their widget types."""
    defaults = packaged_defaults()
    return {
        setting.key: coerce_value(
            setting,
            cfg.get(setting.key, defaults.get(setting.key)),
            defaults.get(setting.key),
        )
        for setting in iter_settings()
    }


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


def validate(friendly: dict, advanced: dict) -> list[str]:
    """Human-readable errors; an empty list means the form can be saved."""
    errors: list[str] = []
    for setting in iter_settings():
        value = friendly.get(setting.key)
        if setting.required and setting.kind in {"str", "choice"} and not str(value or "").strip():
            errors.append(f"{setting.label} must not be empty.")
        if setting.kind == "int":
            try:
                number = int(str(value))
            except (TypeError, ValueError):
                errors.append(f"{setting.label} must be a number.")
                continue
            if not setting.minimum <= number <= setting.maximum:
                errors.append(
                    f"{setting.label} must be between {setting.minimum} and {setting.maximum}."
                )
        elif setting.kind == "choice":
            allowed = {choice for choice, _label in setting.choices}
            if str(value or "") not in allowed:
                errors.append(f"{setting.label}: choose one of the listed values.")
        elif setting.kind == "multi":
            if not isinstance(value, (list, tuple)):
                errors.append(f"{setting.label} must be a list.")
                continue
            allowed = {choice for choice, _label in setting.choices}
            unknown = sorted({str(item) for item in value} - allowed)
            if unknown:
                errors.append(f"{setting.label}: unknown choice(s): {', '.join(unknown)}.")
    for key in ADVANCED_KEYS:
        value = advanced.get(key)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            errors.append(f"Advanced field “{key}” must be a list of strings.")
    return errors


def build_config(current: dict, friendly: dict, advanced: dict) -> dict:
    """Merge the form over the live config, preserving unknown keys."""
    config = dict(current)
    defaults = packaged_defaults()
    for setting in iter_settings():
        config[setting.key] = coerce_value(
            setting,
            friendly.get(setting.key),
            defaults.get(setting.key),
        )
    for key in ADVANCED_KEYS:
        config[key] = list(advanced.get(key, []))
    return config
