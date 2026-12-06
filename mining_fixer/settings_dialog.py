"""Settings window: one form over the add-on's settings registry.

The dialog is a generic view: every widget is chosen from
:class:`mining_fixer.settings_model.Setting.kind`, so a future feature only
adds a ``Setting`` to the registry (and its config key) and gets a control
without touching this file. The pure model owns defaults, coercion, validation
and the merge; this module only builds widgets, reads the form and writes the
same config keys through Anki's add-on manager.
"""

from __future__ import annotations

from aqt.qt import (
    QCheckBox,
    QComboBox,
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
        self._choices: dict[str, QComboBox] = {}
        self._multi: dict[str, dict[str, QCheckBox]] = {}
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
            self._add_setting(form, setting, values)
        return box

    def _add_setting(
        self, form: QFormLayout, setting: settings_model.Setting, values: dict
    ) -> None:
        key = setting.key
        if setting.kind == "bool":
            check = QCheckBox(setting.label)
            check.setChecked(bool(values.get(key, False)))
            check.setToolTip(setting.help)
            self._checks[key] = check
            form.addRow(check)
        elif setting.kind == "int":
            spin = QSpinBox()
            spin.setRange(setting.minimum, setting.maximum)
            spin.setValue(int(values.get(key, setting.minimum)))
            spin.setToolTip(setting.help)
            self._numbers[key] = spin
            form.addRow(QLabel(setting.label), spin)
        elif setting.kind == "str":
            line = QLineEdit(str(values.get(key, "") or ""))
            line.setToolTip(setting.help)
            self._lines[key] = line
            form.addRow(QLabel(setting.label), line)
        elif setting.kind == "choice":
            combo = QComboBox()
            for value, label in setting.choices:
                combo.addItem(label, value)
            index = combo.findData(values.get(key, ""))
            if index >= 0:
                combo.setCurrentIndex(index)
            combo.setToolTip(setting.help)
            self._choices[key] = combo
            form.addRow(QLabel(setting.label), combo)
        elif setting.kind == "multi":
            form.addRow(QLabel(setting.label))
            widget = QWidget()
            inner = QVBoxLayout(widget)
            inner.setContentsMargins(0, 0, 0, 0)
            selected = set(values.get(key, []) or [])
            checks: dict[str, QCheckBox] = {}
            for value, label in setting.choices:
                check = QCheckBox(label)
                check.setChecked(value in selected)
                check.setToolTip(value)
                inner.addWidget(check)
                checks[value] = check
            self._multi[key] = checks
            form.addRow(widget)
        else:
            raise ValueError(f"settings_model: unsupported kind {setting.kind!r} for {setting.key}")
        help_label = QLabel(setting.help)
        help_label.setWordWrap(True)
        help_label.setEnabled(False)
        form.addRow(help_label)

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

    # --- form state ----------------------------------------------------

    def _collect(self) -> tuple[dict, dict | None, list[str]]:
        friendly: dict = {}
        for setting in settings_model.iter_settings():
            key = setting.key
            if setting.kind == "bool":
                friendly[key] = self._checks[key].isChecked()
            elif setting.kind == "int":
                friendly[key] = self._numbers[key].value()
            elif setting.kind == "str":
                friendly[key] = self._lines[key].text().strip()
            elif setting.kind == "choice":
                friendly[key] = self._choices[key].currentData()
            elif setting.kind == "multi":
                friendly[key] = [
                    value for value, check in self._multi[key].items() if check.isChecked()
                ]
            else:
                raise ValueError(
                    f"settings_model: unsupported kind {setting.kind!r} for {setting.key}"
                )
        text = self._advanced.toPlainText() if self._advanced is not None else "{}"
        advanced, errors = settings_model.parse_advanced(text)
        return friendly, advanced, errors

    def _apply_values(self, values: dict) -> None:
        for setting in settings_model.iter_settings():
            key = setting.key
            if setting.kind == "bool":
                self._checks[key].setChecked(bool(values.get(key, False)))
            elif setting.kind == "int":
                self._numbers[key].setValue(int(values.get(key, setting.minimum)))
            elif setting.kind == "str":
                self._lines[key].setText(str(values.get(key, "") or ""))
            elif setting.kind == "choice":
                index = self._choices[key].findData(values.get(key, ""))
                if index >= 0:
                    self._choices[key].setCurrentIndex(index)
            elif setting.kind == "multi":
                selected = set(values.get(key, []) or [])
                for value, check in self._multi[key].items():
                    check.setChecked(value in selected)
            else:
                raise ValueError(
                    f"settings_model: unsupported kind {setting.kind!r} for {setting.key}"
                )

    # --- actions -------------------------------------------------------

    def _on_save(self) -> None:
        friendly, advanced, errors = self._collect()
        if errors:
            showWarning("\n".join(errors), parent=self)
            return
        assert advanced is not None
        validation = settings_model.validate(friendly, advanced)
        if validation:
            showWarning(
                "Mining Fixer: fix these before saving:\n\n"
                + "\n".join(f"• {error}" for error in validation),
                parent=self,
            )
            return
        config = settings_model.build_config(self.cfg, friendly, advanced)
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
        self._apply_values(settings_model.friendly_values(defaults))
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
