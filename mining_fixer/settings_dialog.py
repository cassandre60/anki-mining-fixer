"""Settings window: one form over the add-on's existing config keys.

The dialog is deliberately a view over ``config.json``; the rules (groups,
defaults, validation, merge) live in the pure :mod:`mining_fixer.settings_model`.
This module only builds widgets, reads the form and writes the same config keys
through Anki's add-on manager, so the raw config editor remains a fallback and
there is no second source of truth.
"""

from __future__ import annotations

from aqt.qt import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFontDatabase,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from aqt.utils import showCritical, showWarning, tooltip

from . import settings_model
from .collection_io import addon_name, load_config


class SettingsDialog(QDialog):
    """The form; Save writes the full config back to Anki's add-on storage."""

    def __init__(self, cfg: dict | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._parent_widget = parent
        self.cfg = dict(cfg) if cfg is not None else load_config()
        self._checks: dict[str, QCheckBox] = {}
        self._numbers: dict[str, QSpinBox] = {}
        self._lines: dict[str, QLineEdit] = {}
        self._rule_checks: dict[str, QCheckBox] = {}
        self._advanced: QPlainTextEdit | None = None

        self.setWindowTitle("Mining Fixer — settings")
        self.resize(760, 780)
        outer = QVBoxLayout(self)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        values = settings_model.friendly_values(self.cfg)
        for group in settings_model.FRIENDLY_GROUPS:
            body_layout.addWidget(self._group_box(group, values))
        body_layout.addWidget(self._rules_box())
        body_layout.addWidget(self._advanced_box())
        body_layout.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        buttons = QDialogButtonBox()
        save_button = buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
        cancel_button = buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        defaults_button = buttons.addButton(
            "Restore defaults", QDialogButtonBox.ButtonRole.ActionRole
        )
        assert save_button is not None and cancel_button is not None
        assert defaults_button is not None
        save_button.clicked.connect(self._on_save)
        cancel_button.clicked.connect(self.reject)
        defaults_button.clicked.connect(self._on_defaults)
        outer.addWidget(buttons)

    # --- construction --------------------------------------------------

    def _group_box(self, group: settings_model.Group, values: dict) -> QGroupBox:
        box = QGroupBox(group.title)
        form = QFormLayout(box)
        for setting in group.settings:
            if setting.kind == "bool":
                check = QCheckBox(setting.label)
                check.setChecked(bool(values.get(setting.key, False)))
                check.setToolTip(setting.help)
                self._checks[setting.key] = check
                form.addRow(check)
            elif setting.kind == "int":
                spin = QSpinBox()
                spin.setRange(setting.minimum, setting.maximum)
                spin.setValue(int(values.get(setting.key, setting.minimum)))
                spin.setToolTip(setting.help)
                self._numbers[setting.key] = spin
                form.addRow(QLabel(setting.label), spin)
            else:
                line = QLineEdit(str(values.get(setting.key, "") or ""))
                line.setToolTip(setting.help)
                self._lines[setting.key] = line
                form.addRow(QLabel(setting.label), line)
            help_label = QLabel(setting.help)
            help_label.setWordWrap(True)
            help_label.setEnabled(False)
            form.addRow(help_label)
        return box

    def _rules_box(self) -> QGroupBox:
        box = QGroupBox("Sentence repair")
        form = QFormLayout(box)
        intro = QLabel(
            "Only the selected noise classes are rewritten; every other "
            "character, line break and spacing stays as mined."
        )
        intro.setWordWrap(True)
        form.addRow(intro)
        selected = set(settings_model.selected_rules(self.cfg))
        for rule, label in settings_model.RULE_LABELS:
            check = QCheckBox(label)
            check.setChecked(rule in selected)
            check.setToolTip(rule)
            self._rule_checks[rule] = check
            form.addRow(check)
        return box

    def _advanced_box(self) -> QGroupBox:
        box = QGroupBox("Advanced field lists")
        form = QFormLayout(box)
        intro = QLabel(
            "Note-type field names the add-on may fill or must never copy. "
            "Leave these alone unless you know the note type."
        )
        intro.setWordWrap(True)
        form.addRow(intro)
        edit = QPlainTextEdit()
        edit.setPlainText(settings_model.advanced_json(self.cfg))
        edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        edit.setMinimumHeight(220)
        self._advanced = edit
        form.addRow(edit)
        return box

    # --- actions -------------------------------------------------------

    def _collect(self) -> tuple[dict, list[str], dict | None, list[str]]:
        friendly: dict = {}
        for key, check in self._checks.items():
            friendly[key] = check.isChecked()
        for key, spin in self._numbers.items():
            friendly[key] = spin.value()
        for key, line in self._lines.items():
            friendly[key] = line.text().strip()
        rules = [rule for rule, check in self._rule_checks.items() if check.isChecked()]
        text = self._advanced.toPlainText() if self._advanced is not None else "{}"
        advanced, errors = settings_model.parse_advanced(text)
        return friendly, rules, advanced, errors

    def _on_save(self) -> None:
        friendly, rules, advanced, errors = self._collect()
        if errors:
            showWarning("\n".join(errors), parent=self)
            return
        assert advanced is not None
        validation = settings_model.validate(friendly, rules, advanced)
        if validation:
            showWarning(
                "Mining Fixer: fix these before saving:\n\n"
                + "\n".join(f"• {error}" for error in validation),
                parent=self,
            )
            return
        config = settings_model.build_config(self.cfg, friendly, rules, advanced)
        from aqt import mw

        try:
            if mw is None or not hasattr(mw, "addonManager"):
                raise RuntimeError("Anki is not ready")
            mw.addonManager.writeConfig(addon_name(), config)
        except Exception as exc:
            showWarning(f"Mining Fixer: could not save settings: {exc}", parent=self)
            return
        self.cfg = config
        parent = self._parent_widget
        self.accept()
        tooltip(
            "Mining Fixer: settings saved. They apply from the next card or run.",
            parent=parent,
        )

    def _on_defaults(self) -> None:
        defaults = settings_model.packaged_defaults()
        values = settings_model.friendly_values(defaults)
        for key, check in self._checks.items():
            check.setChecked(bool(values.get(key, False)))
        for key, spin in self._numbers.items():
            spin.setValue(int(values.get(key, spin.minimum())))
        for key, line in self._lines.items():
            line.setText(str(values.get(key, "") or ""))
        selected = set(settings_model.selected_rules(defaults))
        for rule, check in self._rule_checks.items():
            check.setChecked(rule in selected)
        if self._advanced is not None:
            self._advanced.setPlainText(settings_model.advanced_json(defaults))
        tooltip("Mining Fixer: packaged defaults loaded. Press Save to write them.", parent=self)


def open_settings_dialog(parent: QWidget | None = None) -> None:
    """Tools → Mining Fixer: settings..."""
    from aqt import mw

    if mw is None:
        showCritical("Open a profile first.")
        return
    dialog = SettingsDialog(load_config(), parent=parent or mw)
    dialog.exec()
