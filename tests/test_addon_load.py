"""The add-on must import exactly the way Anki imports it.

Anki imports the add-on folder as a package (``__import__(dir_name)``) and
puts a startup error in front of the user if that raises. These tests
reproduce that contract with a minimal ``aqt`` stub, which is also the only
way to exercise the entry point without a running Anki.
"""

from __future__ import annotations

import ast
import importlib
import sys
import types
from pathlib import Path
from typing import Any

import pytest

MENU_LABELS: list[str] = []


def _action(menu, label: str) -> _Action:
    return next(action for action in menu.actions if action.label == label)


class _Action:
    """Minimal QAction stand-in that records its label and connected slot."""

    def __init__(self, label: str) -> None:
        self.label = label
        self.callback = None
        self.triggered = types.SimpleNamespace(connect=self._connect)

    def _connect(self, fn) -> None:
        self.callback = fn

    def fire(self) -> None:
        assert self.callback is not None
        self.callback(False)

    def setShortcut(self, shortcut) -> None:
        self.shortcut = shortcut


class _Menu:
    def __init__(self) -> None:
        self.actions: list[_Action] = []

    def addAction(self, label):
        MENU_LABELS.append(label)
        action = _Action(label)
        self.actions.append(action)
        return action

    def insertSeparator(self, _action):
        return None


def _purge(prefix: str) -> None:
    for name in [n for n in sys.modules if n == prefix or n.startswith(f"{prefix}.")]:
        del sys.modules[name]


@pytest.fixture
def loaded_addon(monkeypatch):
    """Install a stub ``aqt``, then import the add-on as Anki would."""
    MENU_LABELS.clear()
    _purge("aqt")
    _purge("mining_fixer")

    aqt: Any = types.ModuleType("aqt")
    aqt.mw = types.SimpleNamespace(form=types.SimpleNamespace(menuTools=_Menu()))
    aqt.gui_hooks = types.SimpleNamespace(
        main_window_did_init=[],
        browser_will_show_context_menu=[],
        browser_will_show=[],
        reviewer_will_show_context_menu=[],
        card_will_show=[],
        reviewer_did_show_question=[],
        reviewer_did_show_answer=[],
        webview_did_receive_js_message=[],
        operation_did_execute=[],
    )
    qt: Any = types.ModuleType("aqt.qt")
    qt.QAction = lambda text, parent=None: _Action(text)
    qt.QKeySequence = lambda s: s
    utils: Any = types.ModuleType("aqt.utils")
    utils.showInfo = lambda *a, **k: None
    utils.showWarning = lambda *a, **k: None
    utils.tooltip = lambda *a, **k: None
    monkeypatch.setitem(sys.modules, "aqt", aqt)
    monkeypatch.setitem(sys.modules, "aqt.qt", qt)
    monkeypatch.setitem(sys.modules, "aqt.utils", utils)

    module = importlib.import_module("mining_fixer")
    yield module
    _purge("mining_fixer")


def test_entry_point_adds_the_tools_menu_entries(loaded_addon):
    # Pinned literally: these are the strings the user sees in the menu.
    assert MENU_LABELS == [
        "Mining Fixer: preview and apply…",
        "Mining Fixer: undo last run",
        "Mining Fixer: settings...",
    ]


def test_menu_labels_have_no_qt_mnemonic_ampersand(loaded_addon):
    # Qt turns a bare "&" into an accelerator underline (and hides it), so a
    # label like "preview & apply" would render as "preview apply" with a
    # stray underline on the 'a'.
    assert all("&" not in label for label in MENU_LABELS)


def test_menu_registration_is_idempotent(loaded_addon):
    # The same callable is wired to main_window_did_init; if the menu were
    # added twice the user would see duplicate entries.
    hook = sys.modules["aqt"].gui_hooks.main_window_did_init
    assert len(hook) == 1
    hook[0]()
    hook[0]()
    assert MENU_LABELS == [
        loaded_addon.PREVIEW_LABEL,
        loaded_addon.UNDO_LABEL,
        loaded_addon.SETTINGS_LABEL,
    ]


def test_entry_point_reports_the_packaged_version(loaded_addon):
    assert loaded_addon.addon_version() == "0.4.0"


def test_settings_action_opens_the_settings_window(loaded_addon, monkeypatch):
    calls: list[bool] = []
    fake = types.ModuleType("mining_fixer.settings_dialog")
    fake.__dict__["open_settings_dialog"] = lambda: calls.append(True)
    monkeypatch.setitem(sys.modules, "mining_fixer.settings_dialog", fake)
    menu = sys.modules["aqt"].mw.form.menuTools
    _action(menu, loaded_addon.SETTINGS_LABEL).fire()
    assert calls == [True]


def test_entry_point_survives_a_missing_main_window(monkeypatch):
    _purge("aqt")
    _purge("mining_fixer")
    aqt: Any = types.ModuleType("aqt")
    aqt.mw = types.SimpleNamespace(form=None)  # main window not built yet
    aqt.gui_hooks = types.SimpleNamespace(
        main_window_did_init=[],
        browser_will_show_context_menu=[],
        browser_will_show=[],
        reviewer_will_show_context_menu=[],
    )
    utils: Any = types.ModuleType("aqt.utils")
    utils.showInfo = lambda *a, **k: None
    utils.showWarning = lambda *a, **k: None
    monkeypatch.setitem(sys.modules, "aqt", aqt)
    monkeypatch.setitem(sys.modules, "aqt.utils", utils)
    module = importlib.import_module("mining_fixer")
    assert module._menu_added is False
    assert module._REVIEWER_BRIDGE_AVAILABLE is False
    assert module._on_card_will_show("<div>", None, "reviewAnswer") == "<div>"
    _purge("mining_fixer")


def test_browser_context_menu_offers_the_selection_actions(loaded_addon):
    hook = sys.modules["aqt"].gui_hooks.browser_will_show_context_menu
    assert len(hook) == 1
    menu = _Menu()
    hook[0](types.SimpleNamespace(selected_notes=lambda: [1, 2, 3]), menu)
    assert [a.label for a in menu.actions] == [
        "Mining Fixer: preview and apply on selection",
        "Mining Fixer: batch-fix selection…",
        "Mining Fixer: fix selection using reference card…",
    ]


def test_batch_action_runs_the_batch_dialog(loaded_addon, monkeypatch):
    captured: dict[str, object] = {}

    def fake_batch(ids=None, browser=None):
        captured.update(ids=ids, browser=browser)

    monkeypatch.setattr(loaded_addon, "_on_batch_selection", fake_batch)
    hook = sys.modules["aqt"].gui_hooks.browser_will_show_context_menu
    menu = _Menu()
    browser = types.SimpleNamespace(selected_notes=lambda: [4, 5])
    hook[0](browser, menu)
    _action(menu, loaded_addon.BATCH_LABEL).fire()
    assert captured["ids"] == [4, 5]
    assert captured["browser"] is browser


def test_reference_action_runs_on_the_notes_selected_when_the_menu_opened(
    loaded_addon, monkeypatch
):
    captured: dict[str, object] = {}

    def fake_reference(ids=None, browser=None):
        captured.update(ids=ids, browser=browser)

    monkeypatch.setattr(loaded_addon, "_on_reference_selection", fake_reference)
    hook = sys.modules["aqt"].gui_hooks.browser_will_show_context_menu
    menu = _Menu()
    browser = types.SimpleNamespace(selected_notes=lambda: [9, 10])
    hook[0](browser, menu)
    _action(menu, loaded_addon.REFERENCE_LABEL).fire()
    assert captured["ids"] == [9, 10]
    assert captured["browser"] is browser


def test_reference_selection_prompts_and_previews_with_resolved_note(loaded_addon, monkeypatch):
    utils = sys.modules["aqt.utils"]
    sys.modules["aqt"].mw.col = object()
    collection_io = importlib.import_module("mining_fixer.collection_io")

    seen: dict[str, object] = {}
    prompts: list[str] = []

    def get_text(prompt, parent=None):
        prompts.append(prompt)
        return ("1744750540721", 1)

    def resolve(col, entered, cfg):
        seen["entered"] = entered
        seen["cfg"] = cfg
        return 42, None

    captured: dict[str, object] = {}

    def fake_preview(ids=None, browser=None, reference_note_ids=None):
        captured.update(ids=ids, browser=browser, reference_note_ids=reference_note_ids)

    monkeypatch.setattr(utils, "getText", get_text, raising=False)
    monkeypatch.setattr(collection_io, "resolve_reference_note_id", resolve)
    monkeypatch.setattr(loaded_addon, "_run_preview", fake_preview)

    loaded_addon._on_reference_selection([5, 6], browser="B")

    assert len(prompts) == 1
    assert seen["entered"] == "1744750540721"
    seen["entered"] = int(str(seen["entered"]))
    assert seen["entered"] == 1744750540721
    assert isinstance(seen["cfg"], dict)
    assert captured == {"ids": [5, 6], "browser": "B", "reference_note_ids": (42,)}


def test_reference_selection_accepts_an_expression_prompt(loaded_addon, monkeypatch):
    utils = sys.modules["aqt.utils"]
    sys.modules["aqt"].mw.col = object()
    collection_io = importlib.import_module("mining_fixer.collection_io")
    seen: dict[str, object] = {}
    captured: dict[str, object] = {}

    def resolve(col, entered, cfg):
        seen["entered"] = entered
        return 1744750540721, None

    def fake_preview(ids=None, browser=None, reference_note_ids=None):
        captured.update(ids=ids, reference_note_ids=reference_note_ids)

    monkeypatch.setattr(utils, "getText", lambda prompt, parent=None: ("気軽", 1), raising=False)
    monkeypatch.setattr(collection_io, "resolve_reference_note_id", resolve)
    monkeypatch.setattr(loaded_addon, "_run_preview", fake_preview)

    loaded_addon._on_reference_selection([5], browser=None)

    assert seen["entered"] == "気軽"
    assert captured == {"ids": [5], "reference_note_ids": (1744750540721,)}


def test_reference_selection_warns_on_unknown_id(loaded_addon, monkeypatch):
    utils = sys.modules["aqt.utils"]
    sys.modules["aqt"].mw.col = object()
    collection_io = importlib.import_module("mining_fixer.collection_io")
    warnings: list[str] = []
    previewed: list[object] = []

    monkeypatch.setattr(utils, "getText", lambda prompt, parent=None: ("999", 1), raising=False)
    monkeypatch.setattr(
        utils,
        "showWarning",
        lambda text, parent=None: warnings.append(str(text)),
    )
    monkeypatch.setattr(
        collection_io,
        "resolve_reference_note_id",
        lambda col, entered, cfg: (None, "Mining Fixer: no card or note with ID 999 exists."),
    )
    monkeypatch.setattr(
        loaded_addon,
        "_run_preview",
        lambda ids=None, browser=None, reference_note_ids=None: previewed.append(
            reference_note_ids
        ),
    )

    loaded_addon._on_reference_selection([1], browser=None)

    assert len(warnings) == 1
    assert "999" in warnings[0]
    assert previewed == []


class _ReferenceLookupCollection:
    def __init__(self, note_type_id: int | None = 1, rows=()):
        self.models = types.SimpleNamespace(id_for_name=lambda name: note_type_id)
        self.rows = list(rows)
        self.calls: list[tuple[str, tuple]] = []
        self.db = types.SimpleNamespace(execute=self._execute)

    def _execute(self, sql, *args):
        self.calls.append((sql, args))
        return list(self.rows)


def test_resolve_reference_expression_unique_match(loaded_addon):
    collection_io = importlib.import_module("mining_fixer.collection_io")
    col = _ReferenceLookupCollection(rows=[(1744750540721, "気軽\x1fgloss")])

    note_id, problem = collection_io.resolve_reference_note_id(
        col, " 気軽 ", {"note_type_name": "Japanese Note type"}
    )

    assert problem is None
    assert note_id == 1744750540721
    assert col.calls
    sql, args = col.calls[0]
    assert "like" in sql.lower()
    assert args[0] == 1
    assert args[1] == "気軽\x1f%"


def test_resolve_reference_expression_rejects_ambiguity_and_absence(loaded_addon):
    collection_io = importlib.import_module("mining_fixer.collection_io")

    ambiguous = _ReferenceLookupCollection(rows=[(11, "気軽\x1fa"), (22, "気軽\x1fb")])
    note_id, problem = collection_io.resolve_reference_note_id(
        ambiguous, "気軽", {"note_type_name": "Japanese Note type"}
    )
    assert note_id is None
    assert problem and "matches 2 notes" in problem
    assert "11" in problem and "22" in problem

    absent = _ReferenceLookupCollection(rows=[])
    note_id, problem = collection_io.resolve_reference_note_id(
        absent, "気軽", {"note_type_name": "Japanese Note type"}
    )
    assert note_id is None
    assert problem and "no “Japanese Note type” note" in problem

    # SQLite LIKE is ASCII case-insensitive; the exact first-field check must
    # not accept a different spelling.
    wrong_case = _ReferenceLookupCollection(rows=[(33, "Test\x1fx")])
    note_id, problem = collection_io.resolve_reference_note_id(
        wrong_case, "test", {"note_type_name": "Japanese Note type"}
    )
    assert note_id is None
    assert problem and "first field" in problem


def test_resolve_reference_numeric_ids_and_missing_note_type(loaded_addon):
    collection_io = importlib.import_module("mining_fixer.collection_io")

    class Col:
        def get_card(self, entered):
            if entered == 123:
                return types.SimpleNamespace(nid=55)
            raise KeyError(entered)

        def get_note(self, entered):
            if entered == 999:
                return types.SimpleNamespace(id=999)
            raise KeyError(entered)

    assert collection_io.resolve_reference_note_id(Col(), "123", {}) == (55, None)
    assert collection_io.resolve_reference_note_id(Col(), "999", {}) == (999, None)
    note_id, problem = collection_io.resolve_reference_note_id(Col(), "777", {})
    assert note_id is None and problem and "777" in problem

    missing_type = _ReferenceLookupCollection(note_type_id=None)
    note_id, problem = collection_io.resolve_reference_note_id(
        missing_type, "気軽", {"note_type_name": "Missing"}
    )
    assert note_id is None
    assert problem and "not found" in problem


def test_browser_context_menu_is_silent_without_a_selection(loaded_addon):
    hook = sys.modules["aqt"].gui_hooks.browser_will_show_context_menu
    menu = _Menu()
    hook[0](types.SimpleNamespace(selected_notes=lambda: []), menu)
    assert menu.actions == []
    assert MENU_LABELS == [
        loaded_addon.PREVIEW_LABEL,
        loaded_addon.UNDO_LABEL,
        loaded_addon.SETTINGS_LABEL,
    ]


def test_selection_action_runs_on_the_notes_selected_when_the_menu_opened(
    loaded_addon, monkeypatch
):
    captured: dict[str, object] = {}

    def fake_run_preview(ids=None, browser=None):
        captured.update(ids=ids, browser=browser)

    monkeypatch.setattr(loaded_addon, "_run_preview", fake_run_preview)
    hook = sys.modules["aqt"].gui_hooks.browser_will_show_context_menu
    menu = _Menu()
    selection = [7, 8]
    browser = types.SimpleNamespace(selected_notes=lambda: selection)
    hook[0](browser, menu)
    selection.clear()  # the user clicked elsewhere before choosing the action
    _action(menu, loaded_addon.SELECTION_LABEL).fire()
    assert captured["ids"] == [7, 8]
    # The browser instance travels with the run so its editor can be flushed
    # before the writes land.
    assert captured["browser"] is browser


def test_reviewer_context_menu_offers_fix_current_card(loaded_addon, monkeypatch):
    captured: dict[str, object] = {}

    def fake_batch(ids=None, browser=None):
        captured.update(ids=ids, browser=browser)

    monkeypatch.setattr(loaded_addon, "_on_batch_selection", fake_batch)
    hook = sys.modules["aqt"].gui_hooks.reviewer_will_show_context_menu
    assert len(hook) == 1
    menu = _Menu()
    reviewer = types.SimpleNamespace(card=types.SimpleNamespace(nid=42))
    hook[0](reviewer, menu)
    assert [a.label for a in menu.actions] == [loaded_addon.REVIEWER_LABEL]
    _action(menu, loaded_addon.REVIEWER_LABEL).fire()
    assert captured["ids"] == [42]


def test_browser_will_show_adds_shortcut_action(loaded_addon, monkeypatch):
    captured: dict[str, object] = {}

    def fake_batch(ids=None, browser=None):
        captured.update(ids=ids, browser=browser)

    monkeypatch.setattr(loaded_addon, "_on_batch_selection", fake_batch)
    hook = sys.modules["aqt"].gui_hooks.browser_will_show
    assert len(hook) == 1
    actions = []
    browser = types.SimpleNamespace(
        selected_notes=lambda: [101, 102],
        addAction=lambda act: actions.append(act),
    )
    hook[0](browser)
    assert len(actions) == 1
    assert getattr(actions[0], "shortcut", None) == "Ctrl+Alt+F"


def test_shortcut_customizable_via_config(loaded_addon, monkeypatch):
    monkeypatch.setattr(
        loaded_addon,
        "_configured_shortcut",
        lambda: "Ctrl+Shift+X",
    )
    menu = _Menu()
    hook = sys.modules["aqt"].gui_hooks.browser_will_show_context_menu
    hook[0](types.SimpleNamespace(selected_notes=lambda: [1]), menu)
    assert menu.actions[1].shortcut == "Ctrl+Shift+X"


def test_shortcut_can_be_disabled(loaded_addon, monkeypatch):
    monkeypatch.setattr(
        loaded_addon,
        "_configured_shortcut",
        lambda: "",
    )
    menu = _Menu()
    hook = sys.modules["aqt"].gui_hooks.browser_will_show_context_menu
    hook[0](types.SimpleNamespace(selected_notes=lambda: [1]), menu)
    assert getattr(menu.actions[1], "shortcut", None) is None

    actions = []
    browser = types.SimpleNamespace(
        selected_notes=lambda: [1],
        addAction=lambda act: actions.append(act),
    )
    b_hook = sys.modules["aqt"].gui_hooks.browser_will_show
    b_hook[0](browser)
    assert len(actions) == 0


def test_reviewer_shortcut_fires_in_review_mode(loaded_addon, monkeypatch):
    captured: dict[str, object] = {}

    def fake_batch(ids=None, browser=None):
        captured.update(ids=ids, browser=browser)

    monkeypatch.setattr(loaded_addon, "_on_batch_selection", fake_batch)
    aqt = sys.modules["aqt"]
    aqt.mw.state = "review"
    aqt.mw.reviewer = types.SimpleNamespace(card=types.SimpleNamespace(nid=77))
    loaded_addon._on_review_shortcut()
    assert captured["ids"] == [77]

    captured.clear()
    aqt.mw.state = "deckBrowser"
    loaded_addon._on_review_shortcut()
    assert captured == {}


def test_preview_dialog_imports_with_real_anki():
    # Skipped where Anki is not installed (CI installs only pytest + ruff);
    # this is the check that the Qt module has no broken imports or names.
    pytest.importorskip("aqt", reason="needs a real Anki/PyQt6 install")
    importlib.import_module("aqt.qt")  # no stub: fail loudly if only a stub is around
    dialog = importlib.import_module("mining_fixer.preview_dialog")
    assert isinstance(dialog.PreviewDialog, type)
    assert callable(dialog.open_preview_dialog)
    _purge("mining_fixer.preview_dialog")


def test_batch_dialog_runs_non_modal_and_never_hides_for_the_browser():
    # Regression pin (owner reports 2026-12-14: "works but the window
    # closes after clicking", twice): a QDialog run through exec() exits
    # its event loop the moment it is hidden, and hiding parks the window
    # on return-path machinery (poll the Browser closed, then show) that
    # proved unreliable in real Anki. The window must instead run
    # non-modal — open_batch_dialog show()es it and drives it with an
    # explicit QEventLoop, never dialog.exec() — and a row click must
    # never hide it at all: the Browser comes front and the batch window
    # simply waits behind it.
    source = (
        Path(__file__).resolve().parent.parent / "mining_fixer" / "batch_dialog.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    func = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "open_batch_dialog"
    )
    method_calls: list[tuple[str, str]] = []
    for node in ast.walk(func):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        target = node.func.value
        if isinstance(target, ast.Name):
            method_calls.append((target.id, node.func.attr))
    assert ("dialog", "exec") not in method_calls
    assert ("dialog", "show") in method_calls
    assert "QEventLoop" in source

    dialog_class = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "BatchDialog"
    )
    click_handler = next(
        node
        for node in dialog_class.body
        if isinstance(node, ast.FunctionDef) and node.name == "_on_row_clicked"
    )
    click_calls: list[tuple[str, str]] = []
    for node in ast.walk(click_handler):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        target = node.func.value
        if isinstance(target, ast.Name):
            click_calls.append((target.id, node.func.attr))
    assert ("self", "hide") not in click_calls


def test_batch_fix_button_is_not_gated_on_detected_issue_count():
    # Owner report 2026-12-15 (card 1743779085442): selecting the clean
    # 折り入って card alone said "No issues detected" and Fix stayed
    # disabled, so its same-audio neighbour (1743779171814) could never be
    # completed from the batch window. Detection is own-fields only by
    # design (QUALITY Q-C13: cross-card conditions are discovered at solve
    # time and detection never gates the solve scope), so neither the
    # button's enablement nor _on_apply may key on cards_with_issues.
    source = (
        Path(__file__).resolve().parent.parent / "mining_fixer" / "batch_dialog.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    dialog_class = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "BatchDialog"
    )
    on_apply = next(
        node
        for node in dialog_class.body
        if isinstance(node, ast.FunctionDef) and node.name == "_on_apply"
    )
    assert "cards_with_issues" not in ast.dump(on_apply)
    refresh = next(
        node
        for node in dialog_class.body
        if isinstance(node, ast.FunctionDef) and node.name == "_refresh_detection"
    )
    for node in ast.walk(refresh):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "setEnabled"
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "apply_button"
        ):
            assert "cards_with_issues" not in ast.dump(node), ast.unparse(node)


def test_batch_dialog_zero_detection_title_points_at_solving():
    # Owner report 2026-12-15 (screenshot, card 1743779085442): with the
    # detection gate gone (T61) the window still titled a zero-detection
    # selection "No issues detected", which reads as "nothing to fix"
    # even though pressing Fix is exactly what discovers same-line
    # neighbour work. The zero-detection title must say solving can
    # still complete neighbours. The wording itself lives in the pure
    # report helpers (pinned in tests/test_report_summary.py); this pin
    # only guards that the refresh renders through them — including the
    # list heading, so an informational-only selection cannot show a
    # "no issues" title over a "Detected issues" list (owner report
    # 2026-12-17, 殺気 screenshot).
    source = (
        Path(__file__).resolve().parent.parent / "mining_fixer" / "batch_dialog.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    dialog_class = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "BatchDialog"
    )
    refresh = next(
        node
        for node in dialog_class.body
        if isinstance(node, ast.FunctionDef) and node.name == "_refresh_detection"
    )
    called = {
        node.func.id
        for node in ast.walk(refresh)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "detection_title" in called
    assert "detection_list_heading" in called


def test_batch_dialog_lists_neighbour_cards_before_fix():
    # Owner report 2026-12-15: pressing Fix without knowing which
    # neighbour cards it will touch is blind. The detection refresh must
    # render the preview's same-line neighbours (from detect_preview's
    # scope expansion) as their own clickable list.
    source = (
        Path(__file__).resolve().parent.parent / "mining_fixer" / "batch_dialog.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    dialog_class = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "BatchDialog"
    )
    refresh = next(
        node
        for node in dialog_class.body
        if isinstance(node, ast.FunctionDef) and node.name == "_refresh_detection"
    )
    dumped = ast.dump(refresh)
    assert "neighbour_list" in dumped
    assert "neighbours" in dumped


def test_batch_dialog_imports_with_real_anki():
    pytest.importorskip("aqt", reason="needs a real Anki/PyQt6 install")
    importlib.import_module("aqt.qt")
    dialog = importlib.import_module("mining_fixer.batch_dialog")
    assert isinstance(dialog.BatchDialog, type)
    assert callable(dialog.open_batch_dialog)
    _purge("mining_fixer.batch_dialog")


def test_japanese_support_lookup_finds_the_reading_engine(loaded_addon, monkeypatch):
    # The engine is ``reading.mecab`` (a module-level ``MecabController`` in
    # the add-on's ``reading`` submodule), not an attribute of the package.
    # Looking only at the package returned None, so the furigana dimension
    # silently reported itself unavailable and a sentence completion that
    # needed a rebuilt ruby shipped unchecked (the 正道 card).
    from mining_fixer import collection_io

    controller = types.SimpleNamespace(reading=lambda sentence: sentence)
    reading: Any = types.ModuleType("3918629684.reading")
    reading.mecab = controller
    package: Any = types.ModuleType("3918629684")
    package.reading = reading
    monkeypatch.setitem(sys.modules, "3918629684", package)
    monkeypatch.setitem(sys.modules, "3918629684.reading", reading)
    assert collection_io._japanese_support_mecab() is controller


def test_japanese_support_lookup_accepts_a_package_level_controller(loaded_addon, monkeypatch):
    from mining_fixer import collection_io

    controller = types.SimpleNamespace(reading=lambda sentence: sentence)
    package: Any = types.ModuleType("3918629684")
    package.mecab = controller
    monkeypatch.setitem(sys.modules, "3918629684", package)
    monkeypatch.delitem(sys.modules, "3918629684.reading", raising=False)
    assert collection_io._japanese_support_mecab() is controller


def test_japanese_support_lookup_is_none_without_the_addon(loaded_addon, monkeypatch):
    from mining_fixer import collection_io

    monkeypatch.delitem(sys.modules, "3918629684", raising=False)
    monkeypatch.delitem(sys.modules, "3918629684.reading", raising=False)
    assert collection_io._japanese_support_mecab() is None


def test_undo_keeps_run_log_when_all_writes_fail(loaded_addon, monkeypatch, tmp_path):
    from mining_fixer import collection_io
    from mining_fixer.applier import ApplyDecision, FieldWrite

    log_file = tmp_path / "run-20261117-120000-000000.json"
    log_file.write_text('{"records": []}', encoding="utf-8")
    warnings: list[str] = []
    aqt_mod: Any = sys.modules["aqt"]
    utils_mod: Any = sys.modules["aqt.utils"]
    aqt_mod.mw.col = object()
    utils_mod.showWarning = lambda msg, *a, **k: warnings.append(msg)

    monkeypatch.setattr(collection_io, "latest_run_log", lambda: (log_file, {"records": []}))
    monkeypatch.setattr(
        collection_io,
        "restore_from_log",
        lambda col, log: ApplyDecision(
            field_writes=[FieldWrite(1, "Sentence", "restore", "new", "old")]
        ),
    )
    monkeypatch.setattr(collection_io, "apply_decision", lambda col, dec: 0)

    loaded_addon._on_undo()
    assert log_file.exists(), "undo log must not be archived when no writes landed"
    assert any("undo log kept" in msg for msg in warnings)


# --- Reviewer answer-side control ---------------------------------------


def _reviewer_card(nid=123, mid=42, tags=()):
    note = types.SimpleNamespace(mid=mid, has_tag=lambda tag: tag in tags)
    return types.SimpleNamespace(nid=nid, note=lambda: note)


def _review_preview(*, self_row=True, neighbour_row=False, clean=False):
    """A narrow reviewer Preview with optional rows for self/neighbour."""
    from mining_fixer.matching import NoteRecord
    from mining_fixer.plan import OP_BOLD_CLOZE_WORD, Plan, PlannedWrite

    records = {
        123: NoteRecord(
            note_id=123,
            notetype_id=42,
            fields={"Expression": "何じゃ", "Sentence": "何じゃそれ", "Definition": "what"},
        ),
        456: NoteRecord(
            note_id=456,
            notetype_id=42,
            fields={"Expression": "別", "Sentence": "別です", "Definition": "other"},
        ),
    }
    if clean:
        return types.SimpleNamespace(
            plan=Plan(reasons={123: "no-parent-that-fills"}),
            records_by_id=records,
            neighbours=(456,),
            word_duplicates=(),
            error=None,
        )
    rows = []
    if self_row:
        rows.append(
            PlannedWrite(
                note_id=123,
                field="Sentence",
                op=OP_BOLD_CLOZE_WORD,
                old_value="何じゃそれ",
                new_value="<b>何じゃ</b>それ",
                default_checked=True,
            )
        )
    if neighbour_row:
        rows.append(
            PlannedWrite(
                note_id=456,
                field="Sentence",
                op=OP_BOLD_CLOZE_WORD,
                old_value="別です",
                new_value="<b>別</b>です",
                default_checked=True,
            )
        )
    return types.SimpleNamespace(
        plan=Plan(writes=tuple(rows)),
        records_by_id=records,
        neighbours=(456,) if neighbour_row else (),
        word_duplicates=(),
        error=None,
    )


def _configure_reviewer_mw(loaded_addon, mid=42, config=None):
    aqt_mod = sys.modules["aqt"]
    aqt_mod.mw.col = types.SimpleNamespace(
        models=types.SimpleNamespace(id_for_name=lambda name: mid)
    )
    values = {
        "note_type_name": "Mining",
        "optout_tag": "no-autofill",
        "applied_tag": "auto-filled",
    }
    values.update(config or {})
    aqt_mod.mw.addonManager = types.SimpleNamespace(getConfig=lambda name: values)


def test_reviewer_hooks_register_the_narrow_status_check_on_both_sides(loaded_addon):
    hooks = sys.modules["aqt"].gui_hooks
    assert loaded_addon._on_js_message in hooks.webview_did_receive_js_message
    assert loaded_addon._on_card_will_show in hooks.card_will_show
    assert loaded_addon._on_operation_did_execute in hooks.operation_did_execute
    # Q-A15/T89: the same narrow plan runs when either side is shown, so a
    # front-broken card gets its front button before the answer is revealed.
    assert loaded_addon._on_reviewer_did_show_question in hooks.reviewer_did_show_question
    assert loaded_addon._on_reviewer_did_show_answer in hooks.reviewer_did_show_answer


def test_card_will_show_leaves_other_render_paths_alone(loaded_addon):
    for kind in ("previewAnswer", "previewQuestion", "clayoutAnswer"):
        assert loaded_addon._on_card_will_show("<div>card</div>", None, kind) == ("<div>card</div>")


def test_card_will_show_renders_checking_on_the_answer_only(loaded_addon):
    """Q-A15/T86: with no cached status the answer shows the visible
    'Checking…' chip while the fast quick check runs; the question stays
    untouched (never a question-side prefetch)."""
    _configure_reviewer_mw(loaded_addon)
    out = loaded_addon._on_card_will_show("<div>answer</div>", _reviewer_card(), "reviewAnswer")
    assert "<div>answer</div>" in out
    assert "Checking…" in out
    assert "<button" in out
    assert " disabled" in out
    assert "onclick" not in out
    assert out.index("Checking…") < out.index("<div>answer</div>")

    out = loaded_addon._on_card_will_show("<div>question</div>", _reviewer_card(), "reviewQuestion")
    assert out == "<div>question</div>"


def test_card_will_show_hides_an_opted_out_card(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    out = loaded_addon._on_card_will_show(
        "<div>answer</div>", _reviewer_card(tags=("no-autofill",)), "reviewAnswer"
    )
    assert out == "<div>answer</div>"


def test_card_will_show_hides_a_cached_clean_status(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    rs = loaded_addon.reviewer_status
    status = rs.clean(123)
    loaded_addon._STATUS_CACHE[123] = (loaded_addon._STATUS_EPOCH, status)
    out = loaded_addon._on_card_will_show("<div>answer</div>", _reviewer_card(), "reviewAnswer")
    assert out == "<div>answer</div>"


def test_card_will_show_renders_a_cached_needs_status_above_the_template(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    rs = loaded_addon.reviewer_status
    status = rs.Status(rs.State.NEEDS, 123, "Fix this card", "2 writes")
    loaded_addon._STATUS_CACHE[123] = (loaded_addon._STATUS_EPOCH, status)
    out = loaded_addon._on_card_will_show("<div>answer</div>", _reviewer_card(), "reviewAnswer")
    assert "Fix this card" in out
    assert "display:none" not in out
    assert "onclick" in out
    # The control is in normal flow, above the template's own content.
    assert out.index("Fix this card") < out.index("<div>answer</div>")


def test_card_will_show_keeps_a_back_only_status_off_the_question(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    rs = loaded_addon.reviewer_status
    status = rs.Status(rs.State.NEEDS, 123, "Fix this card", "2 writes")
    loaded_addon._STATUS_CACHE[123] = (loaded_addon._STATUS_EPOCH, status)
    out = loaded_addon._on_card_will_show("<div>question</div>", _reviewer_card(), "reviewQuestion")
    assert out == "<div>question</div>"


def test_card_will_show_renders_a_front_status_on_the_question(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    rs = loaded_addon.reviewer_status
    status = rs.Status(rs.State.NEEDS, 123, "Fix this card", "2 writes", front=True)
    loaded_addon._STATUS_CACHE[123] = (loaded_addon._STATUS_EPOCH, status)
    out = loaded_addon._on_card_will_show("<div>question</div>", _reviewer_card(), "reviewQuestion")
    assert "Fix this card" in out
    assert "display:none" not in out
    assert out.index("Fix this card") < out.index("<div>question</div>")


def test_status_from_preview_passes_the_card_record_for_front_detection(loaded_addon):
    from mining_fixer.matching import NoteRecord
    from mining_fixer.plan import OP_BOLD_CLOZE_WORD, Plan, PlannedWrite

    _configure_reviewer_mw(loaded_addon)
    record = NoteRecord(
        note_id=123,
        notetype_id=42,
        fields={"Expression": "何じゃ", "Sentence": "（ｷﾘｱ）今の振動は なんじゃ？"},
        tags=frozenset(),
    )
    row = PlannedWrite(
        note_id=123,
        field="Sentence",
        op=OP_BOLD_CLOZE_WORD,
        old_value=record.get("Sentence"),
        new_value="（ｷﾘｱ）今の振動は <b>なんじゃ</b>？",
        default_checked=True,
    )
    preview = types.SimpleNamespace(
        plan=Plan(writes=(row,)), records_by_id={123: record}, neighbours=()
    )
    status = loaded_addon._status_from_preview(123, preview)
    assert status.state is loaded_addon.reviewer_status.State.NEEDS
    assert status.front is True


def test_status_from_preview_names_word_duplicates(loaded_addon):
    # Owner report 2026-12-16: the reviewer click writes the same-word
    # duplicate too (Q-D18), so the chip must name it before the click.
    from mining_fixer.matching import NoteRecord
    from mining_fixer.plan import OP_FILL, Plan, PlannedWrite

    _configure_reviewer_mw(loaded_addon)
    record = NoteRecord(
        note_id=123,
        notetype_id=42,
        fields={"Expression": "縁", "Definition": "gloss"},
        tags=frozenset(),
    )
    row = PlannedWrite(
        note_id=456,
        field="Definition",
        op=OP_FILL,
        old_value="",
        new_value="gloss",
        default_checked=True,
    )
    preview = types.SimpleNamespace(
        plan=Plan(writes=(row,)),
        records_by_id={123: record},
        neighbours=(),
        word_duplicates=(456,),
    )
    status = loaded_addon._status_from_preview(123, preview)
    assert status.state is loaded_addon.reviewer_status.State.NEEDS
    assert status.label == "Fix 1 same-word duplicate"
    assert status.writes == 1


def test_card_will_show_keeps_a_fixed_status_visible(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    rs = loaded_addon.reviewer_status
    loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 2))
    out = loaded_addon._on_card_will_show("<div>answer</div>", _reviewer_card(), "reviewAnswer")
    assert "Fixed ✓" in out
    assert "display:none" not in out


def test_a_front_fix_confirmation_survives_on_the_question(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    rs = loaded_addon.reviewer_status
    loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 2, front=True))
    out = loaded_addon._on_card_will_show("<div>question</div>", _reviewer_card(), "reviewQuestion")
    assert "Fixed ✓" in out


def test_an_answer_fix_confirmation_does_not_leak_onto_the_question(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    rs = loaded_addon.reviewer_status
    loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 2))
    out = loaded_addon._on_card_will_show("<div>question</div>", _reviewer_card(), "reviewQuestion")
    assert "Fixed ✓" not in out


def test_a_collection_bump_drops_the_fixed_confirmation(loaded_addon):
    """A content change under the card ends the post-click confirmation.

    The fixer's own Apply bumps the epoch *before* it stores the confirmation
    (``_fix_applied``), so dropping the slot in the bump does not lose the
    feedback for the fix just written; any later change — a live edit, undo,
    another Apply — must not keep claiming the card is fixed.
    """
    _configure_reviewer_mw(loaded_addon)
    rs = loaded_addon.reviewer_status
    loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 2))
    loaded_addon._bump_status_epoch()
    assert loaded_addon._FIXED_SLOT is None
    out = loaded_addon._on_card_will_show("<div>answer</div>", _reviewer_card(), "reviewAnswer")
    assert "Fixed ✓" not in out


def test_a_locked_card_never_renders_a_fixed_confirmation(loaded_addon):
    """The lock wins over a not-yet-invalidated confirmation.

    Anki redraws the reviewer from its own ``operation_did_execute`` handler,
    which runs before this add-on's, so a render can race the invalidation
    that follows a tag edit adding ``no-autofill``.
    """
    _configure_reviewer_mw(loaded_addon)
    rs = loaded_addon.reviewer_status
    loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 2))
    out = loaded_addon._on_card_will_show(
        "<div>answer</div>", _reviewer_card(tags=("no-autofill",)), "reviewAnswer"
    )
    assert out == "<div>answer</div>"


def test_no_unsolicited_planning_on_render_operation_or_status_message(loaded_addon, monkeypatch):
    """Q-A15: rendering a card, a collection notification, and a rendered
    status bridge message must never start planning — only a fix click may.

    The stubs record before raising because both handlers swallow exceptions
    by design (rule 10); recording is what makes the violation visible.
    """
    _configure_reviewer_mw(loaded_addon)
    collection_io = importlib.import_module("mining_fixer.collection_io")

    calls: list[str] = []

    def forbidden(name):
        def run(*args, **kwargs):
            calls.append(name)
            raise AssertionError(f"unsolicited planning via {name}")

        return run

    monkeypatch.setattr(
        collection_io, "plan_reviewer_in_background", forbidden("plan_reviewer_in_background")
    )
    monkeypatch.setattr(
        collection_io, "plan_preview_in_background", forbidden("plan_preview_in_background")
    )

    rs = loaded_addon.reviewer_status
    loaded_addon._STATUS_CACHE[123] = (loaded_addon._STATUS_EPOCH, rs.clean(123))
    loaded_addon._on_card_will_show("<div>answer</div>", _reviewer_card(), "reviewAnswer")
    loaded_addon._on_card_will_show("<div>question</div>", _reviewer_card(), "reviewQuestion")
    loaded_addon._on_operation_did_execute(types.SimpleNamespace(note_text=True), None)
    context = types.SimpleNamespace(
        card=types.SimpleNamespace(nid=123),
        web=types.SimpleNamespace(eval=lambda js: None),
        state="answer",
        mw=sys.modules["aqt"].mw,
    )
    handled, _ = loaded_addon._on_js_message((False, None), f"{rs.STATUS_MESSAGE}123", context)

    assert handled is True
    assert calls == []
    # The notification still invalidates in memory — it just never plans.
    assert loaded_addon._STATUS_CACHE == {}


def test_reviewer_answer_hook_requests_the_fast_check(loaded_addon, monkeypatch):
    """Q-A15/T86: revealing the answer starts the back-card quick check."""
    _configure_reviewer_mw(loaded_addon)
    calls: list[int] = []
    monkeypatch.setattr(loaded_addon, "_request_status", lambda nid: calls.append(nid))
    loaded_addon._on_reviewer_did_show_answer(_reviewer_card())
    assert calls == [123]


def test_reviewer_question_show_requests_the_narrow_check(loaded_addon, monkeypatch):
    """T89: revealing the question starts the same narrow plan, so a broken
    front shows its button without waiting for the answer; rendering the
    question itself still starts no work."""
    _configure_reviewer_mw(loaded_addon)
    calls: list[int] = []
    monkeypatch.setattr(loaded_addon, "_request_status", lambda nid: calls.append(nid))
    loaded_addon._on_reviewer_did_show_question(_reviewer_card())
    assert calls == [123]
    calls.clear()
    loaded_addon._on_card_will_show("<div>question</div>", _reviewer_card(), "reviewQuestion")
    assert calls == []


def test_question_hook_injects_a_front_button_when_the_plan_lands(loaded_addon):
    """T89 regression: the question side gets the front button on first show
    once the narrow plan selects a front repair."""
    _configure_reviewer_mw(loaded_addon)
    sys.modules["aqt"].mw.state = "review"
    _, evals = _reviewer_stub("question")
    loaded_addon._STATUS_IN_FLIGHT = 123
    loaded_addon._STATUS_EPOCH_AT_START = loaded_addon._STATUS_EPOCH
    loaded_addon._status_done(123, _review_preview(self_row=True))
    cached = loaded_addon._cached_status(123)
    assert cached is not None and cached.front is True
    assert evals and ("insertAdjacentHTML" in evals[-1] or "outerHTML" in evals[-1])
    out = loaded_addon._on_card_will_show("<div>question</div>", _reviewer_card(), "reviewQuestion")
    assert "Fix this card" in out


def test_answer_hook_clears_other_cards_fixed_slot_and_skips_current_fixed(
    loaded_addon, monkeypatch
):
    _configure_reviewer_mw(loaded_addon)
    rs = loaded_addon.reviewer_status
    calls: list[int] = []
    monkeypatch.setattr(loaded_addon, "_request_status", calls.append)

    loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 2))
    loaded_addon._on_reviewer_did_show_answer(_reviewer_card())
    assert calls == []

    loaded_addon._FIXED_SLOT = (456, rs.applied(456, 1, 2))
    loaded_addon._on_reviewer_did_show_answer(_reviewer_card())
    assert loaded_addon._FIXED_SLOT is None
    assert calls == [123]


def test_answer_hook_skips_locked_and_unconfigured_cards(loaded_addon, monkeypatch):
    _configure_reviewer_mw(loaded_addon)
    calls: list[int] = []
    monkeypatch.setattr(loaded_addon, "_request_status", calls.append)
    loaded_addon._on_reviewer_did_show_answer(_reviewer_card(tags=("no-autofill",)))
    loaded_addon._on_reviewer_did_show_answer(_reviewer_card(mid=99))
    assert calls == []


def test_request_status_returns_without_collection(loaded_addon, monkeypatch):
    _configure_reviewer_mw(loaded_addon)
    calls: list[int] = []
    collection_io = importlib.import_module("mining_fixer.collection_io")
    monkeypatch.setattr(
        collection_io, "plan_reviewer_in_background", lambda *a: calls.append(1) or True
    )
    monkeypatch.setattr(
        loaded_addon,
        "mw",
        types.SimpleNamespace(
            col=None, reviewer=types.SimpleNamespace(card=types.SimpleNamespace(nid=123))
        ),
    )
    loaded_addon._request_status(123)
    assert calls == []
    assert loaded_addon._STATUS_IN_FLIGHT is None


def test_request_status_cached_skips_update_during_fix(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    _, evals = _reviewer_stub("answer")
    rs = loaded_addon.reviewer_status
    loaded_addon._STATUS_CACHE[123] = (
        loaded_addon._STATUS_EPOCH,
        rs.Status(rs.State.NEEDS, 123, "Fix this card"),
    )
    loaded_addon._FIX_IN_FLIGHT = 123
    try:
        loaded_addon._request_status(123)
    finally:
        loaded_addon._FIX_IN_FLIGHT = None
    assert evals == []


def test_status_done_is_derived_from_the_exact_plan(loaded_addon):
    """Q-A15/T87: the button is shown iff the cached plan selects rows;
    the self-only, neighbour-only, clean and left-alone cases all come from
    the plan (no heuristic detector can invent a button)."""
    _configure_reviewer_mw(loaded_addon)
    sys.modules["aqt"].mw.state = "review"
    _, evals = _reviewer_stub("answer")
    rs = loaded_addon.reviewer_status
    cases = (
        (_review_preview(self_row=True), rs.State.NEEDS, "Fix this card"),
        (_review_preview(self_row=False, neighbour_row=True), rs.State.NEEDS, "Fix 1 neighbour"),
        (_review_preview(self_row=False, neighbour_row=False), rs.State.CLEAN, "Nothing to fix ✓"),
        (_review_preview(clean=True), rs.State.LEFT, "No card to copy from"),
    )
    for preview, state, label in cases:
        loaded_addon._STATUS_CACHE.clear()
        loaded_addon._STATUS_IN_FLIGHT = 123
        loaded_addon._STATUS_EPOCH_AT_START = loaded_addon._STATUS_EPOCH
        loaded_addon._status_done(123, preview)
        cached = loaded_addon._cached_status(123)
        assert cached is not None and cached.state is state
        assert cached.label == label
    assert evals


def test_status_done_plan_names_clicked_neighbour_only_when_it_has_rows(loaded_addon):
    """Q-A15/T87: the label names a same-line neighbour exactly when the
    cached plan selects rows for it — no heuristic over/under-promising."""
    _configure_reviewer_mw(loaded_addon)
    sys.modules["aqt"].mw.state = "review"
    _reviewer_stub("answer")
    loaded_addon._STATUS_IN_FLIGHT = 123
    loaded_addon._STATUS_EPOCH_AT_START = loaded_addon._STATUS_EPOCH
    loaded_addon._status_done(123, _review_preview(self_row=True, neighbour_row=False))
    cached = loaded_addon._cached_status(123)
    assert cached is not None and cached.label == "Fix this card"
    assert cached.neighbour_notes == 0

    loaded_addon._STATUS_IN_FLIGHT = 123
    loaded_addon._STATUS_EPOCH_AT_START = loaded_addon._STATUS_EPOCH
    loaded_addon._status_done(123, _review_preview(self_row=True, neighbour_row=True))
    cached = loaded_addon._cached_status(123)
    assert cached is not None and cached.label == "Fix this card + 1 neighbour"
    assert cached.neighbour_notes == 1


def test_status_done_stale_left_card_never_requests_pending(loaded_addon, monkeypatch):
    _configure_reviewer_mw(loaded_addon)
    _, _ = _reviewer_stub("answer")
    sys.modules["aqt"].mw.reviewer.card = types.SimpleNamespace(nid=999)
    calls: list[int] = []
    monkeypatch.setattr(loaded_addon, "_request_status", calls.append)
    loaded_addon._STATUS_IN_FLIGHT = 123
    loaded_addon._STATUS_PENDING = None
    loaded_addon._STATUS_EPOCH_AT_START = loaded_addon._STATUS_EPOCH - 1
    loaded_addon._status_done(123, _review_preview())
    assert calls == []


def test_status_failed_skips_update_during_fix(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    _, evals = _reviewer_stub("answer")
    loaded_addon._FIX_IN_FLIGHT = 123
    try:
        loaded_addon._status_failed(123, RuntimeError("boom"))
    finally:
        loaded_addon._FIX_IN_FLIGHT = None
    assert evals == []


def test_status_failed_pending_guards(loaded_addon, monkeypatch):
    _configure_reviewer_mw(loaded_addon)
    _reviewer_stub("answer")
    calls: list[int] = []
    monkeypatch.setattr(loaded_addon, "_request_status", calls.append)
    loaded_addon._FIX_IN_FLIGHT = 123
    loaded_addon._STATUS_PENDING = None
    try:
        loaded_addon._status_failed(123, RuntimeError("boom"))
        assert calls == []
        loaded_addon._STATUS_PENDING = 123
        loaded_addon._status_failed(123, RuntimeError("boom"))
        assert calls == []
    finally:
        loaded_addon._FIX_IN_FLIGHT = None


def test_no_answer_hook_without_the_js_bridge(monkeypatch):
    _purge("aqt")
    _purge("mining_fixer")
    aqt: Any = types.ModuleType("aqt")
    aqt.mw = types.SimpleNamespace(form=types.SimpleNamespace(menuTools=_Menu()))
    aqt.gui_hooks = types.SimpleNamespace(
        main_window_did_init=[],
        browser_will_show_context_menu=[],
        browser_will_show=[],
        reviewer_will_show_context_menu=[],
        card_will_show=[],
        reviewer_did_show_question=[],
        reviewer_did_show_answer=[],
        operation_did_execute=[],
    )
    qt: Any = types.ModuleType("aqt.qt")
    qt.QAction = lambda text, parent=None: _Action(text)
    qt.QKeySequence = lambda s: s
    utils: Any = types.ModuleType("aqt.utils")
    utils.showInfo = lambda *a, **k: None
    utils.showWarning = lambda *a, **k: None
    utils.tooltip = lambda *a, **k: None
    monkeypatch.setitem(sys.modules, "aqt", aqt)
    monkeypatch.setitem(sys.modules, "aqt.qt", qt)
    monkeypatch.setitem(sys.modules, "aqt.utils", utils)
    assert importlib.import_module("mining_fixer")._REVIEWER_BRIDGE_AVAILABLE is False
    assert aqt.gui_hooks.reviewer_did_show_question == []
    assert aqt.gui_hooks.reviewer_did_show_answer == []
    assert aqt.gui_hooks.card_will_show == []


def test_request_status_uses_the_narrow_reviewer_planner(loaded_addon, monkeypatch):
    """Q-A15/T87: the status comes from the exact narrow plan the click
    applies (not a heuristic detector, not the whole-deck planner)."""
    _configure_reviewer_mw(loaded_addon)
    aqt_mod = sys.modules["aqt"]
    aqt_mod.mw.reviewer = types.SimpleNamespace(
        card=types.SimpleNamespace(nid=123), state="answer", web=None
    )
    collection_io = importlib.import_module("mining_fixer.collection_io")
    calls: list[int] = []

    def narrow(parent, cfg, note_id, on_success, on_failure):
        calls.append(note_id)
        return True

    def forbidden(*args, **kwargs):
        raise AssertionError("the reviewer status must not use the whole-deck planner")

    monkeypatch.setattr(collection_io, "plan_reviewer_in_background", narrow)
    monkeypatch.setattr(collection_io, "plan_preview_in_background", forbidden)
    monkeypatch.setattr(collection_io, "reviewer_check_in_background", forbidden)

    loaded_addon._request_status(123)

    assert calls == [123]
    assert loaded_addon._STATUS_IN_FLIGHT == 123


def test_status_done_updates_the_control_and_hides_a_clean_plan(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    sys.modules["aqt"].mw.state = "review"
    _, evals = _reviewer_stub("answer")
    rs = loaded_addon.reviewer_status
    loaded_addon._STATUS_IN_FLIGHT = 123
    loaded_addon._STATUS_EPOCH_AT_START = loaded_addon._STATUS_EPOCH
    loaded_addon._status_done(123, _review_preview(self_row=True))
    cached = loaded_addon._cached_status(123)
    assert cached is not None and cached.state is rs.State.NEEDS
    assert cached.label == "Fix this card"
    assert evals and ("outerHTML" in evals[-1] or "insertAdjacentHTML" in evals[-1])

    clean_evals = []
    sys.modules["aqt"].mw.reviewer.web = types.SimpleNamespace(
        eval=lambda js: clean_evals.append(js)
    )
    loaded_addon._STATUS_IN_FLIGHT = 123
    loaded_addon._STATUS_EPOCH_AT_START = loaded_addon._STATUS_EPOCH
    loaded_addon._status_done(123, _review_preview(clean=True))
    cached = loaded_addon._cached_status(123)
    assert cached is not None and cached.state is rs.State.LEFT
    assert rs.should_show(cached) is False
    assert clean_evals and "el.remove()" in clean_evals[-1]


def test_cached_preview_requires_both_epoch_and_note_match(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    preview = _review_preview(self_row=True)
    loaded_addon._PREVIEW_SLOT = (loaded_addon._STATUS_EPOCH - 1, 123, preview)
    assert loaded_addon._cached_preview(123) is None
    loaded_addon._PREVIEW_SLOT = (loaded_addon._STATUS_EPOCH, 999, preview)
    assert loaded_addon._cached_preview(123) is None
    loaded_addon._PREVIEW_SLOT = (loaded_addon._STATUS_EPOCH, 123, preview)
    assert loaded_addon._cached_preview(123) is preview


def test_status_done_never_caches_an_error_preview(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    sys.modules["aqt"].mw.state = "review"
    _reviewer_stub("answer")
    from mining_fixer.plan import Plan

    preview = types.SimpleNamespace(
        plan=Plan(), records_by_id={}, neighbours=(), word_duplicates=(), error="boom"
    )
    loaded_addon._STATUS_IN_FLIGHT = 123
    loaded_addon._STATUS_EPOCH_AT_START = loaded_addon._STATUS_EPOCH
    loaded_addon._status_done(123, preview)
    assert loaded_addon._PREVIEW_SLOT is None
    cached = loaded_addon._cached_status(123)
    assert cached is not None and cached.state is loaded_addon.reviewer_status.State.ERROR


def test_reviewer_click_reuses_the_cached_narrow_preview(loaded_addon, monkeypatch):
    """Q-A15/T87: the click reuses the exact preview the button came from."""
    _configure_reviewer_mw(loaded_addon)
    reviewer = types.SimpleNamespace(
        card=types.SimpleNamespace(nid=123),
        state="answer",
        web=types.SimpleNamespace(eval=lambda js: None),
    )
    sys.modules["aqt"].mw.reviewer = reviewer
    preview = _review_preview(self_row=True)
    loaded_addon._PREVIEW_SLOT = (loaded_addon._STATUS_EPOCH, 123, preview)
    seen: list[object] = []
    monkeypatch.setattr(
        loaded_addon,
        "_fix_plan_ready",
        lambda r, nid, p: seen.append((nid, p)),
    )
    collection_io = importlib.import_module("mining_fixer.collection_io")

    def forbidden(*args, **kwargs):
        raise AssertionError("a cached preview must not be planned again")

    monkeypatch.setattr(collection_io, "plan_reviewer_in_background", forbidden)
    loaded_addon._start_reviewer_fix(reviewer, 123)
    assert seen == [(123, preview)]
    assert loaded_addon._FIX_IN_FLIGHT == 123


def test_reviewer_fix_uses_the_bounded_reviewer_planner(loaded_addon, monkeypatch):
    """Q-A12: the click fast path also plans the bounded scene window."""
    _configure_reviewer_mw(loaded_addon)
    aqt_mod = sys.modules["aqt"]
    reviewer = types.SimpleNamespace(
        card=types.SimpleNamespace(nid=123),
        state="answer",
        web=types.SimpleNamespace(eval=lambda js: None),
    )
    aqt_mod.mw.reviewer = reviewer
    collection_io = importlib.import_module("mining_fixer.collection_io")

    calls: list[int] = []

    def bounded(parent, cfg, note_id, on_success, on_failure):
        calls.append(note_id)
        return True

    def forbidden(*args, **kwargs):
        raise AssertionError("the reviewer fix must not use the whole-deck planner")

    monkeypatch.setattr(collection_io, "plan_reviewer_in_background", bounded)
    monkeypatch.setattr(collection_io, "plan_preview_in_background", forbidden)

    loaded_addon._start_reviewer_fix(reviewer, 123)

    assert calls == [123]
    assert loaded_addon._FIX_IN_FLIGHT == 123


def test_reviewer_cache_is_dropped_on_every_watched_epoch_change_ask_first(loaded_addon):
    """Q-A12: no content write can serve a stale status or cached plan."""
    rs = loaded_addon.reviewer_status

    def keep() -> None:
        loaded_addon._STATUS_CACHE.clear()
        loaded_addon._STATUS_CACHE[123] = (loaded_addon._STATUS_EPOCH, rs.clean(123))
        loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 1))

    def assert_kept() -> None:
        assert 123 in loaded_addon._STATUS_CACHE
        assert loaded_addon._FIXED_SLOT is not None

    def assert_dropped() -> None:
        assert loaded_addon._STATUS_CACHE == {}
        assert loaded_addon._FIXED_SLOT is None

    # Every content/config write invalidates the cache.
    for flag in ("note_text", "note", "tag", "notetype", "config", "deck_config"):
        keep()
        loaded_addon._on_operation_did_execute(types.SimpleNamespace(**{flag: True}), None)
        assert_dropped()

    # Deck membership changes set exactly one of card/deck (Anki 26.09):
    # adding/renaming a deck sets deck, set_deck/suspend set card.
    for shape in ({"deck": True}, {"card": True}):
        keep()
        loaded_addon._on_operation_did_execute(types.SimpleNamespace(**shape), None)
        assert_dropped()

    # An answer reports card+deck+mtime+study_queues; it changes only
    # scheduling, so neither the cache nor the epoch may move.
    answer = types.SimpleNamespace(
        card=True,
        deck=True,
        mtime=True,
        browser_table=True,
        browser_sidebar=True,
        study_queues=True,
        scheduling=True,
    )
    keep()
    epoch = loaded_addon._STATUS_EPOCH
    loaded_addon._on_operation_did_execute(answer, None)
    assert epoch == loaded_addon._STATUS_EPOCH
    assert_kept()

    # A bare mtime bump (save/sync bookkeeping) is not a content change.
    keep()
    epoch = loaded_addon._STATUS_EPOCH
    loaded_addon._on_operation_did_execute(types.SimpleNamespace(mtime=True), None)
    assert epoch == loaded_addon._STATUS_EPOCH
    assert_kept()


def test_a_live_edit_withdraws_the_fixed_chip_and_shows_checking_after(loaded_addon, monkeypatch):
    """Saving an edit on the live card must not leave a stale ``Fixed ✓`` —
    and must not start planning either (Q-A15).

    The editor's save fires ``operation_did_execute`` with ``note_text``; the
    handler drops the confirmation and removes the chip from the card already
    on screen. The next render shows ``Checking…`` again (the quick check
    re-runs when an answer is shown, not from the edit notification).
    """
    _configure_reviewer_mw(loaded_addon)
    sys.modules["aqt"].mw.state = "review"
    _, evals = _reviewer_stub("answer")
    rs = loaded_addon.reviewer_status
    loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 2))
    collection_io = importlib.import_module("mining_fixer.collection_io")
    calls: list[str] = []

    def forbidden(*args, **kwargs):
        calls.append("plan")
        raise AssertionError("a live edit must not start planning")

    monkeypatch.setattr(collection_io, "plan_reviewer_in_background", forbidden)

    loaded_addon._on_operation_did_execute(types.SimpleNamespace(note_text=True), None)

    assert loaded_addon._FIXED_SLOT is None
    assert calls == []
    assert len(evals) == 1
    assert "el.remove()" in evals[0]
    # And the next render of the same card no longer resurrects the claim:
    # it shows the checking chip until the answer-side quick check runs.
    out = loaded_addon._on_card_will_show("<div>answer</div>", _reviewer_card(), "reviewAnswer")
    assert "Fixed ✓" not in out
    assert "Checking…" in out


def test_a_live_edit_on_the_question_removes_a_front_fixed_chip_without_reprobing(
    loaded_addon, monkeypatch
):
    _configure_reviewer_mw(loaded_addon)
    sys.modules["aqt"].mw.state = "review"
    _, evals = _reviewer_stub("question")
    rs = loaded_addon.reviewer_status
    loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 2, front=True))
    collection_io = importlib.import_module("mining_fixer.collection_io")
    calls: list[str] = []

    def forbidden(*args, **kwargs):
        calls.append("plan")
        raise AssertionError("a live edit must not start planning")

    monkeypatch.setattr(collection_io, "plan_reviewer_in_background", forbidden)

    loaded_addon._on_operation_did_execute(types.SimpleNamespace(note=True), None)

    assert loaded_addon._FIXED_SLOT is None
    assert calls == []
    assert len(evals) == 1
    assert "el.remove()" in evals[0]


def test_a_live_edit_never_replans_a_needs_chip(loaded_addon, monkeypatch):
    """Q-A15: a content change drops the cache in memory and leaves the chip
    on screen untouched — no fresh plan is computed without a click."""
    _configure_reviewer_mw(loaded_addon)
    sys.modules["aqt"].mw.state = "review"
    _, evals = _reviewer_stub("answer")
    collection_io = importlib.import_module("mining_fixer.collection_io")
    calls: list[str] = []

    def forbidden(*args, **kwargs):
        calls.append("plan")
        raise AssertionError("a live edit must not start planning")

    monkeypatch.setattr(collection_io, "plan_reviewer_in_background", forbidden)

    loaded_addon._on_operation_did_execute(types.SimpleNamespace(tag=True), None)

    assert calls == []
    assert evals == []


def test_answering_a_card_keeps_the_fixed_confirmation(loaded_addon, monkeypatch):
    """An answer changes only scheduling: no invalidation, no re-probe."""
    _configure_reviewer_mw(loaded_addon)
    sys.modules["aqt"].mw.state = "review"
    _, evals = _reviewer_stub("answer")
    rs = loaded_addon.reviewer_status
    loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 2))
    collection_io = importlib.import_module("mining_fixer.collection_io")
    calls: list[str] = []

    def forbidden(*args, **kwargs):
        calls.append("plan")
        raise AssertionError("answering a card must not start planning")

    monkeypatch.setattr(collection_io, "plan_reviewer_in_background", forbidden)
    answer = types.SimpleNamespace(card=True, deck=True, mtime=True, study_queues=True)

    loaded_addon._on_operation_did_execute(answer, None)

    assert loaded_addon._FIXED_SLOT is not None
    assert calls == []
    assert evals == []


def test_a_content_change_outside_review_drops_the_chip_quietly(loaded_addon):
    _configure_reviewer_mw(loaded_addon)
    sys.modules["aqt"].mw.state = "browser"
    _, evals = _reviewer_stub("answer")
    rs = loaded_addon.reviewer_status
    loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 2))

    loaded_addon._on_operation_did_execute(types.SimpleNamespace(note_text=True), None)

    assert loaded_addon._FIXED_SLOT is None
    assert evals == []


def _reviewer_stub(state="question"):
    evals: list[str] = []
    reviewer = types.SimpleNamespace(
        card=types.SimpleNamespace(nid=123),
        state=state,
        web=types.SimpleNamespace(eval=lambda js: evals.append(js)),
    )
    sys.modules["aqt"].mw.reviewer = reviewer
    return reviewer, evals


def test_update_control_removes_a_stale_back_only_control_from_the_question_side(loaded_addon):
    _, evals = _reviewer_stub()
    rs = loaded_addon.reviewer_status
    loaded_addon._update_control(123, rs.Status(rs.State.NEEDS, 123, "Fix this card"))
    assert len(evals) == 1
    assert "el.remove()" in evals[0]
    assert "insertAdjacentHTML" not in evals[0]
    assert "outerHTML" not in evals[0]


def test_update_control_injects_a_front_status_on_the_question_side(loaded_addon):
    _, evals = _reviewer_stub()
    rs = loaded_addon.reviewer_status
    loaded_addon._update_control(123, rs.Status(rs.State.NEEDS, 123, "Fix this card", front=True))
    assert len(evals) == 1
    assert "insertAdjacentHTML" in evals[0]


def test_back_only_recompute_keeps_active_fixing_on_the_question_side(loaded_addon):
    _, evals = _reviewer_stub()
    rs = loaded_addon.reviewer_status
    loaded_addon._FIX_IN_FLIGHT = 123
    loaded_addon._update_control(123, rs.Status(rs.State.NEEDS, 123, "Fix this card"))
    assert evals == []


def test_back_only_recompute_keeps_fixed_confirmation_on_the_question_side(loaded_addon):
    _, evals = _reviewer_stub()
    rs = loaded_addon.reviewer_status
    loaded_addon._FIXED_SLOT = (123, rs.applied(123, 1, 2, front=True))
    loaded_addon._update_control(123, rs.clean(123))
    assert evals == []


def test_update_control_lets_a_question_fix_update_its_own_side(loaded_addon):
    _, evals = _reviewer_stub()
    rs = loaded_addon.reviewer_status
    # The clicked fix's lifecycle (Fixing… → Fixed ✓) is not a status probe:
    # the explicit override updates the side where the click happened.
    loaded_addon._update_control(123, rs.fixing(123), question=True)
    loaded_addon._update_control(123, rs.applied(123, 1, 2), question=True)
    assert len(evals) == 2


def test_update_control_still_injects_any_status_on_the_answer_side(loaded_addon):
    _, evals = _reviewer_stub("answer")
    rs = loaded_addon.reviewer_status
    loaded_addon._update_control(123, rs.Status(rs.State.NEEDS, 123, "Fix this card"))
    assert len(evals) == 1
    assert "insertAdjacentHTML" in evals[0]


def test_redraw_reviewer_side_re_questions_with_fresh_html_and_the_answer(
    loaded_addon, monkeypatch
):
    _configure_reviewer_mw(loaded_addon)
    evals: list[str] = []
    shown: list[tuple[str, str]] = []

    def card_will_show(text, card, kind):
        shown.append((kind, text))
        return text + "<!--hooked-->"

    monkeypatch.setattr(
        loaded_addon,
        "gui_hooks",
        types.SimpleNamespace(card_will_show=card_will_show),
    )
    reviewer = types.SimpleNamespace(
        state="question",
        card=types.SimpleNamespace(
            nid=123,
            question=lambda: "<div>question</div>",
            answer=lambda: "<div>answer</div>",
            load=lambda: None,
        ),
        _mungeQA=lambda value: value.replace("<div>", '<div class="card">'),
        web=types.SimpleNamespace(eval=lambda js: evals.append(js)),
    )
    assert loaded_addon._redraw_reviewer_side(reviewer)
    assert shown == [("reviewQuestion", '<div class="card">question</div>')]
    assert len(evals) == 1
    call = evals[0]
    assert call.startswith("_showQuestion(")
    # Both sides travel: the fresh answer is cached for the later flip.
    assert "question" in call and "answer" in call
    assert "document.body.className" in call
    assert "_showAnswer(" not in call


def test_redraw_reviewer_side_re_answers_from_the_live_note(loaded_addon, monkeypatch):
    _configure_reviewer_mw(loaded_addon)
    evals: list[str] = []
    monkeypatch.setattr(
        loaded_addon,
        "gui_hooks",
        types.SimpleNamespace(card_will_show=lambda text, card, kind: text),
    )
    reviewer = types.SimpleNamespace(
        state="answer",
        card=types.SimpleNamespace(answer=lambda: "<div>answer</div>", load=lambda: None),
        _mungeQA=lambda value: value,
        web=types.SimpleNamespace(eval=lambda js: evals.append(js)),
    )
    assert loaded_addon._redraw_reviewer_side(reviewer)
    assert evals == ['_showAnswer("<div>answer</div>");']


def test_a_question_click_keeps_the_fixed_confirmation_on_the_front(loaded_addon, monkeypatch):
    _configure_reviewer_mw(loaded_addon)
    reviewer, _ = _reviewer_stub("question")
    monkeypatch.setattr(loaded_addon, "_refresh_after_fix", lambda _reviewer: None)
    result = types.SimpleNamespace(writes=1, modified=1, problems=(), log_path="run.json")
    loaded_addon._fix_applied(reviewer, 123, result)
    slot = loaded_addon._FIXED_SLOT
    assert slot is not None and slot[1].front is True
    out = loaded_addon._on_card_will_show("<div>question</div>", _reviewer_card(), "reviewQuestion")
    assert "Fixed ✓" in out


def test_an_answer_click_keeps_the_fixed_confirmation_off_the_question(loaded_addon, monkeypatch):
    _configure_reviewer_mw(loaded_addon)
    reviewer, _ = _reviewer_stub("answer")
    monkeypatch.setattr(loaded_addon, "_refresh_after_fix", lambda _reviewer: None)
    result = types.SimpleNamespace(writes=1, modified=1, problems=(), log_path="run.json")
    loaded_addon._fix_applied(reviewer, 123, result)
    slot = loaded_addon._FIXED_SLOT
    assert slot is not None and slot[1].front is False
    out = loaded_addon._on_card_will_show("<div>question</div>", _reviewer_card(), "reviewQuestion")
    assert "Fixed ✓" not in out


def test_a_front_fix_with_a_warning_keeps_the_fixed_confirmation(loaded_addon, monkeypatch):
    _configure_reviewer_mw(loaded_addon)
    reviewer, _ = _reviewer_stub("question")
    monkeypatch.setattr(loaded_addon, "_refresh_after_fix", lambda _reviewer: None)
    monkeypatch.setattr(loaded_addon, "_show_info", lambda message: None)
    result = types.SimpleNamespace(
        writes=1,
        modified=1,
        problems=("card 123: could not confirm the write",),
        log_path="run.json",
    )
    loaded_addon._fix_applied(reviewer, 123, result)
    slot = loaded_addon._FIXED_SLOT
    assert slot is not None and slot[1].front is True
    out = loaded_addon._on_card_will_show("<div>question</div>", _reviewer_card(), "reviewQuestion")
    assert "Fixed ✓" in out


def test_a_landed_fix_with_problems_tooltips_instead_of_a_modal(loaded_addon, monkeypatch, capsys):
    # Owner decision 2026-12-15: writes landed -> quiet tooltip + console
    # problems, no modal interrupting the review; the warning chip stays.
    _configure_reviewer_mw(loaded_addon)
    reviewer, _ = _reviewer_stub("answer")
    monkeypatch.setattr(loaded_addon, "_refresh_after_fix", lambda _reviewer: None)
    infos: list[str] = []
    tooltips: list[str] = []
    monkeypatch.setattr(loaded_addon, "_show_info", infos.append)
    monkeypatch.setattr(loaded_addon, "_tooltip", tooltips.append)
    result = types.SimpleNamespace(
        writes=2,
        modified=1,
        problems=("note 123 Sentence (furigana): ruby does not match the sentence",),
        log_path="run.json",
    )
    loaded_addon._fix_applied(reviewer, 123, result)
    assert infos == []
    assert tooltips == ["Mining Fixer: fixed 1 card · 2 changes · undo in Tools."]
    assert "furigana no longer matches" in capsys.readouterr().out
    slot = loaded_addon._FIXED_SLOT
    assert slot is not None and slot[1].state is loaded_addon.reviewer_status.State.FIXED


def test_a_fix_that_wrote_nothing_still_shows_the_problem_modal(loaded_addon, monkeypatch):
    _configure_reviewer_mw(loaded_addon)
    reviewer, _ = _reviewer_stub("answer")
    monkeypatch.setattr(loaded_addon, "_refresh_after_fix", lambda _reviewer: None)
    infos: list[str] = []
    monkeypatch.setattr(loaded_addon, "_show_info", infos.append)
    result = types.SimpleNamespace(
        writes=1,
        modified=0,
        problems=("nothing was written",),
        log_path=None,
    )
    loaded_addon._fix_applied(reviewer, 123, result)
    assert len(infos) == 1
    assert "Nothing was changed." in infos[0]


def test_card_will_show_ignores_other_note_types(loaded_addon):
    _configure_reviewer_mw(loaded_addon, mid=42)
    out = loaded_addon._on_card_will_show(
        "<div>answer</div>", _reviewer_card(mid=99), "reviewAnswer"
    )
    assert out == "<div>answer</div>"


def test_card_will_show_honours_the_off_switch(loaded_addon):
    _configure_reviewer_mw(loaded_addon, config={"reviewer_control": False})
    out = loaded_addon._on_card_will_show("<div>answer</div>", _reviewer_card(), "reviewAnswer")
    assert out == "<div>answer</div>"


def test_bridge_status_message_is_swallowed_without_starting_work(loaded_addon, monkeypatch):
    """Q-A15: a status bridge message never starts a plan or a fix — only the
    fix message (the button click) may start work."""
    calls: list[int] = []
    monkeypatch.setattr(
        loaded_addon,
        "_start_reviewer_fix",
        lambda reviewer, nid: calls.append(nid),
    )
    reviewer = types.SimpleNamespace(
        card=types.SimpleNamespace(nid=123),
        web=types.SimpleNamespace(eval=lambda js: None),
        state="answer",
        mw=sys.modules["aqt"].mw,
    )
    assert loaded_addon._on_js_message(
        (False, None), "mining_fixer:reviewer:status:123", reviewer
    ) == (True, None)
    assert calls == []
    # A late message from a card the user already left must not retarget.
    assert loaded_addon._on_js_message(
        (False, None), "mining_fixer:reviewer:status:999", reviewer
    ) == (True, None)
    assert calls == []


def test_bridge_fix_message_routes_to_the_fix(loaded_addon, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(
        loaded_addon,
        "_start_reviewer_fix",
        lambda reviewer, nid: calls.append(nid),
    )
    reviewer = types.SimpleNamespace(
        card=types.SimpleNamespace(nid=123),
        web=types.SimpleNamespace(eval=lambda js: None),
        state="answer",
        mw=sys.modules["aqt"].mw,
    )
    assert loaded_addon._on_js_message(
        (False, None), "mining_fixer:reviewer:fix:123", reviewer
    ) == (True, None)
    assert calls == [123]


def test_foreign_bridge_messages_are_not_swallowed(loaded_addon):
    assert loaded_addon._on_js_message((False, None), "other:thing", object()) == (
        False,
        None,
    )
