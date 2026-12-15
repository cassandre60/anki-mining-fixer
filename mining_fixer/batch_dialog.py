"""Batch dialog: one screen, one button — everything fixable gets fixed.

Opening the window only *detects* issues on the selected cards' own fields
(cheap, engine-free — QUALITY Q-C13); the expensive solving (scene
matching, word winners, reading engine) runs when the user presses Fix.
The policy (what may be written, and which guards block it) lives in
``batch.py``; there are no options to tick: every dimension the config
enables runs in one pass, in the enforced order (a sentence is cleaned
before its furigana is regenerated — `plan.py` feeds the post-write
sentence to the reading engine). The config keys remain the escape hatch
for anyone who wants a dimension off; the window itself stays out of the
way.

Detection runs on Anki's background task manager with progress, so even a
whole-deck selection never blocks the UI thread waiting for counts.

Every glance-list row carries its note id: clicking a row opens that card
in the Browser so it can be seen firsthand before a bulk run is committed
(QUALITY Q-A14). The window therefore runs non-modal (see
``open_batch_dialog``) and is never hidden for a row click: an ``exec()``
dialog would block the Browser, and hiding one exits its event loop and
closes it. The Browser comes front; this window waits behind it. Opening
a card writes nothing.
"""

from __future__ import annotations

import contextlib
import queue

from aqt.qt import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QEventLoop,
    QFont,
    QFontDatabase,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    Qt,
    QTimer,
    QVBoxLayout,
    QWidget,
)
from aqt.utils import showCritical, showInfo, tooltip

from .applier import ApplyDecision, run_after_editor_saved
from .batch import default_ops, select
from .collection_io import (
    DetectionPreview,
    MiningApplyProgress,
    apply_plan_to_fixpoint,
    build_batch_decision,
    detect_preview,
    detect_preview_in_background,
    load_config,
    notify_collection_changed,
    open_note_in_browser,
    plan_preview,
    write_detection_report,
)
from .matching import NoteRecord
from .plan import INFORMATIONAL_CATEGORIES
from .report import (
    GLANCE_LIMIT,
    apply_result_lines,
    apply_result_tooltip,
    detection_breakdown,
    detection_lines_with_notes,
    print_problems,
    render_detection_summary,
)

#: The scope checkbox, worded so the user knows exactly what it widens.
NEIGHBOUR_LABEL = "Also fix the other cards mined from the same subtitle line"

#: Muted styling for the summary line (works in both Anki themes).
_MUTED = "color: #888;"

#: Why a glance-list row is clickable, on the list and on each row.
_OPEN_CARD_HINT = "Click to see this card in the Browser — close the Browser to come back here"


class BatchDialog(QDialog):
    """What a bulk run will do, in one short paragraph, and a button to do it."""

    def __init__(
        self,
        col,
        cfg: dict | None = None,
        scope_note_ids=None,
        browser=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.col = col
        self.cfg = dict(cfg) if cfg is not None else load_config()
        self.browser = browser
        self.scope_note_ids = list(scope_note_ids) if scope_note_ids is not None else None
        self.detection: DetectionPreview | None = None
        self.records_by_id: dict[int, NoteRecord] = {}
        self.neighbour_records_by_id: dict[int, NoteRecord] = {}
        # (cfg, scope) — the decision is built at Fix time, not before.
        self.pending: tuple[dict, tuple[int, ...]] | None = None
        self._left_total = 0
        self._closed = False
        self._busy = False

        self.setWindowTitle("Mining Fixer")
        self.resize(720, 560)
        layout = QVBoxLayout(self)

        title = QLabel("Detecting…")
        font = QFont()
        font.setBold(True)
        font.setPointSize(13)
        title.setFont(font)
        self.title = title
        layout.addWidget(title)

        self.summary = QLabel("Reading your selection…")
        self.summary.setStyleSheet(_MUTED)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.neighbour_box = QCheckBox(NEIGHBOUR_LABEL)
        self.neighbour_box.setChecked(bool(self.cfg.get("fix_neighbours", True)))
        self.neighbour_box.setToolTip(
            "Cards sharing this scene's Sentence Audio (the same subtitle line), "
            "plus a selected fragment's scene parent, are fixed in the same run. "
            "Unticked, the same-line neighbours are left alone; same-word "
            "duplicates with an empty Definition are still fixed unless the "
            "setting is off. Detection above covers the selection itself; "
            "the neighbour cards like yours are listed below by name."
        )
        self.neighbour_box.toggled.connect(self._on_scope_toggled)
        layout.addWidget(self.neighbour_box)

        self.changes_label = QLabel("Detected issues — click a card to see it in the Browser")
        changes_font = QFont()
        changes_font.setBold(True)
        self.changes_label.setFont(changes_font)
        self.changes_label.setVisible(False)
        layout.addWidget(self.changes_label)
        self.changes_list = QListWidget()
        self.changes_list.setVisible(False)
        self.changes_list.setMaximumHeight(200)
        self.changes_list.setAlternatingRowColors(True)
        self.changes_list.setToolTip(_OPEN_CARD_HINT)
        self.changes_list.itemClicked.connect(self._on_row_clicked)
        layout.addWidget(self.changes_list)

        self.neighbour_label = QLabel(
            "Same-line neighbours Fix will also check — click a card to see it in the Browser"
        )
        neighbour_font = QFont()
        neighbour_font.setBold(True)
        self.neighbour_label.setFont(neighbour_font)
        self.neighbour_label.setVisible(False)
        layout.addWidget(self.neighbour_label)
        self.neighbour_list = QListWidget()
        self.neighbour_list.setVisible(False)
        self.neighbour_list.setMaximumHeight(160)
        self.neighbour_list.setAlternatingRowColors(True)
        self.neighbour_list.setToolTip(_OPEN_CARD_HINT)
        self.neighbour_list.itemClicked.connect(self._on_row_clicked)
        layout.addWidget(self.neighbour_list)

        self.left_button = QPushButton("")
        self.left_button.setVisible(False)
        self.left_button.clicked.connect(self._toggle_left_alone)
        layout.addWidget(self.left_button)
        self.left_list = QListWidget()
        self.left_list.setVisible(False)
        self.left_list.setMaximumHeight(160)
        self.left_list.setToolTip(_OPEN_CARD_HINT)
        self.left_list.itemClicked.connect(self._on_row_clicked)
        layout.addWidget(self.left_list)

        layout.addStretch(1)
        box = QDialogButtonBox()
        self.apply_button = QPushButton("Fix")
        self.apply_button.setDefault(True)
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self._on_apply)
        preview_button = QPushButton("Report…")
        preview_button.setEnabled(False)
        preview_button.clicked.connect(self._on_view_report)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.reject)
        box.addButton(self.apply_button, QDialogButtonBox.ButtonRole.AcceptRole)
        box.addButton(preview_button, QDialogButtonBox.ButtonRole.ActionRole)
        box.addButton(close_button, QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(box)
        self.preview_button = preview_button

        # Detection progress from the QueryOp worker thread: its callback
        # only enqueues (thread-safe, no Qt), this timer drains the newest
        # entry onto the label (Q-P1).
        self._progress_queue: queue.SimpleQueue[tuple[int, str, int, int]] = queue.SimpleQueue()
        self._progress_token = -1
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(200)
        self._progress_timer.timeout.connect(self._poll_planning_progress)

        self._start_detection()

    # --- planning -----------------------------------------------------

    def _on_scope_toggled(self, checked: bool) -> None:
        """Neighbour completion is a solve-time choice: detection counts the
        selection itself, so toggling only updates the config (and the
        summary footnote) — no re-detection runs."""
        self.cfg = {**self.cfg, "fix_neighbours": bool(checked)}
        if self.detection is not None and not self._busy:
            self._refresh_detection()

    def _start_detection(self) -> None:
        """Detect issues on the selection in the background (once, on open)."""
        self._set_busy(True)
        token = 1
        self._progress_token = token

        def worker_progress(label: str, done: int, total: int) -> None:
            # Runs on the QueryOp worker thread: enqueue only, never touch Qt.
            self._progress_queue.put((token, label, done, total))

        started = detect_preview_in_background(
            self,
            self.cfg,
            self.scope_note_ids,
            self._detection_done,
            self._detection_failed,
            progress=worker_progress,
        )
        if started:
            self._progress_timer.start()
            return
        try:
            preview = detect_preview(
                self.col,
                self.cfg,
                self.scope_note_ids,
                progress=self._sync_planning_progress,
            )
        except Exception as exc:
            self._detection_failed(exc)
            return
        self._detection_done(preview)

    def _detection_done(self, preview: DetectionPreview) -> None:
        if self._closed:
            return
        self.detection = preview
        if preview.records_by_id:
            self.records_by_id = preview.records_by_id
        self.neighbour_records_by_id = getattr(preview, "neighbour_records_by_id", {}) or {}
        self._set_busy(False)

    def _detection_failed(self, exc: Exception) -> None:
        if self._closed:
            return
        self.detection = DetectionPreview(error=f"Detection failed: {exc}")
        self._set_busy(False)

    def _poll_planning_progress(self) -> None:
        """Drain the worker's progress queue onto the summary label (UI thread)."""
        latest: tuple[int, str, int, int] | None = None
        while True:
            try:
                item = self._progress_queue.get_nowait()
            except queue.Empty:
                break
            if item[0] == self._progress_token:
                latest = item
        if latest is not None and self._busy and not self._closed:
            self._show_planning_progress(latest[1], latest[2], latest[3])

    def _show_planning_progress(self, label: str, done: int, total: int) -> None:
        if label and label != "Planning cards":
            if total > 1:
                self.summary.setText(f"{label}… {done:,} of {total:,}")
            else:
                self.summary.setText(f"{label}…")
        elif total:
            self.summary.setText(f"Planning… {done:,} of {total:,} cards")
        else:
            self.summary.setText("Planning…")

    def _sync_planning_progress(self, label: str, done: int, total: int) -> None:
        """Synchronous-fallback progress (UI thread): repaint as we go."""
        if self._closed:
            return
        self._show_planning_progress(label, done, total)
        with contextlib.suppress(Exception):
            from aqt.qt import QApplication

            QApplication.processEvents()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            self.summary.setText("Detecting issues…")
            self.apply_button.setEnabled(False)
        else:
            self._progress_timer.stop()
            self._refresh_detection()

    # --- state --------------------------------------------------------

    def _refresh_detection(self) -> None:
        if self.detection is None:
            return
        preview = self.detection
        if preview.error:
            self.title.setText("Mining Fixer")
            self.summary.setText(preview.error)
            self.apply_button.setEnabled(False)
            self.preview_button.setEnabled(False)
            self.changes_label.setVisible(False)
            self.changes_list.setVisible(False)
            self.neighbour_label.setVisible(False)
            self.neighbour_list.setVisible(False)
            self.left_button.setVisible(False)
            self.left_list.setVisible(False)
            return
        report = preview.report
        assert report is not None
        if report.cards_with_issues:
            noun = "card" if report.cards_with_issues == 1 else "cards"
            self.title.setText(f"{report.cards_with_issues} {noun} with detected issues")
        else:
            self.title.setText(
                "No issues detected on selected cards — Fix also completes same-line neighbours"
            )

        parts = [preview.scope_label] if preview.scope_label else []
        breakdown = detection_breakdown(report)
        if breakdown:
            parts.append(f"detected: {breakdown}")
        informational = detection_breakdown(report, INFORMATIONAL_CATEGORIES)
        if informational:
            parts.append(f"also detected (needs a sibling): {informational}")
        clean = report.total - report.any_flagged - report.opted_out
        if clean:
            parts.append(f"{clean} with no detected issues")
        if report.opted_out:
            parts.append(f"{report.opted_out} opted out")
        neighbours = tuple(getattr(preview, "neighbours", ()) or ())
        if self.neighbour_box.isChecked():
            if neighbours:
                noun = "neighbour card" if len(neighbours) == 1 else "neighbour cards"
                parts.append(f"{len(neighbours)} same-line {noun} will also be checked")
            else:
                parts.append("solving also completes same-line neighbours")
        self.summary.setText(" · ".join(parts))

        lines = detection_lines_with_notes(report, self.records_by_id)
        self.changes_label.setVisible(bool(lines))
        self.changes_list.setVisible(bool(lines))
        self.changes_list.clear()
        for note_id, line in lines:
            row_item = QListWidgetItem(line)
            if note_id is not None:
                row_item.setData(Qt.ItemDataRole.UserRole, note_id)
                row_item.setToolTip(_OPEN_CARD_HINT)
            self.changes_list.addItem(row_item)

        # Same-line neighbours solving will also plan for, named before
        # Fix is pressed (owner report 2026-12-15). Shown only while the
        # neighbour checkbox is on — unticked, solving leaves them alone.
        show_neighbours = bool(neighbours) and self.neighbour_box.isChecked()
        self.neighbour_label.setVisible(show_neighbours)
        self.neighbour_list.setVisible(show_neighbours)
        self.neighbour_list.clear()
        if show_neighbours:
            for note_id in neighbours[:GLANCE_LIMIT]:
                record = self.neighbour_records_by_id.get(note_id)
                expression = record.get("Expression") if record is not None else ""
                row_item = QListWidgetItem(f"{expression or note_id} — note {note_id}")
                row_item.setData(Qt.ItemDataRole.UserRole, note_id)
                row_item.setToolTip(_OPEN_CARD_HINT)
                self.neighbour_list.addItem(row_item)
            if len(neighbours) > GLANCE_LIMIT:
                self.neighbour_list.addItem(
                    QListWidgetItem(
                        f"… and {len(neighbours) - GLANCE_LIMIT} more — "
                        "the full list is in the apply report"
                    )
                )

        optout_tag = self.cfg.get("optout_tag", "no-autofill")
        opted_out = [
            (note_id, record)
            for note_id, record in self.records_by_id.items()
            if optout_tag in record.tags
        ]
        self.left_button.setText(f"Show opted-out cards ({len(opted_out)})")
        self.left_button.setVisible(bool(opted_out))
        self._left_total = len(opted_out)
        self.left_list.clear()
        for note_id, record in opted_out[:GLANCE_LIMIT]:
            expression = record.get("Expression") if record is not None else ""
            row_item = QListWidgetItem(f"{expression or note_id} — opted out (no-autofill)")
            row_item.setData(Qt.ItemDataRole.UserRole, note_id)
            row_item.setToolTip(_OPEN_CARD_HINT)
            self.left_list.addItem(row_item)
        if len(opted_out) > GLANCE_LIMIT:
            self.left_list.addItem(
                QListWidgetItem(
                    f"… and {len(opted_out) - GLANCE_LIMIT} more — the report has the full list"
                )
            )

        self.preview_button.setEnabled(True)
        self.apply_button.setText("Fix selected cards")
        # Detection is own-fields only (QUALITY Q-C13): a clean selected
        # card can still owe same-line neighbour work that only solving
        # discovers, so Fix is enabled once detection has run — the
        # detected count never gates the solve scope.
        self.apply_button.setEnabled(not self._busy)

    def _toggle_left_alone(self) -> None:
        self._toggle(self.left_button, self.left_list, self._left_total, "opted-out cards")

    def _toggle(self, button: QPushButton, view: QListWidget, total: int, noun: str) -> None:
        visible = not view.isVisible()
        view.setVisible(visible)
        # The widget's own count is capped, so the real total travels with it.
        button.setText(f"{'Hide' if visible else 'Show'} {noun} ({total})")

    # --- actions ------------------------------------------------------

    def _on_row_clicked(self, row_item: QListWidgetItem) -> None:
        """Open the clicked row's card in the Browser, firsthand.

        The window runs non-modal (see ``open_batch_dialog``) precisely so
        the Browser can be used alongside it, and this handler never hides
        or closes the window: hiding an ``exec()`` dialog exits its loop
        and closes it (the first versions' bug, twice reported), and
        parking on hide/show machinery proved just as fragile. The
        Browser is raised above this window, which waits behind it exactly
        as it was — close or minimise the Browser, or click this window,
        to come back. Nothing is written here: inspecting a card (even
        editing it in the Browser) cannot stale-proof the run, because
        Apply re-asserts every row against the live collection. The
        "… and N more" overflow rows carry no note id and do nothing.
        """
        note_id = row_item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(note_id, int) or isinstance(note_id, bool) or self._closed:
            return
        browser = open_note_in_browser(self.col, note_id)
        if browser is None:
            showInfo(f"Could not open card {note_id} in the Browser.", parent=self)
            return
        self.browser = browser
        # DialogManager.open already raises an existing Browser and a new
        # one's constructor shows it; raise again so a Browser created
        # behind this window still comes front. Best-effort only.
        with contextlib.suppress(Exception):
            browser.raise_()
            browser.activateWindow()

    def _on_apply(self) -> None:
        # Solving runs only now, after the user agreed (QUALITY Q-C13):
        # hand the config + selection to _finish_batch, which builds the
        # full plan under the progress bar before writing anything.
        if self.detection is None or self.detection.report is None:
            return
        # No detected-issue gate (QUALITY Q-C13): cross-card work such as
        # same-line neighbour completion is discovered by solving, which
        # always plans the whole selection from here.
        self.pending = (dict(self.cfg), tuple(self.scope_note_ids or ()))
        self.accept()

    def _on_view_report(self) -> None:
        """The detection report inside Anki — no file trip required.

        Nothing here writes to the collection; the file copy is an explicit
        save inside the viewer.
        """
        if self.detection is None or self.detection.report is None:
            return
        report = render_detection_summary(
            self.detection.report,
            self.records_by_id,
            {"scope": self.detection.report.total},
        )

        viewer = QDialog(self)
        viewer.setWindowTitle("Mining Fixer — detected issues (nothing was changed)")
        viewer.resize(780, 620)
        layout = QVBoxLayout(viewer)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        view.setPlainText(report)
        layout.addWidget(view)
        box = QDialogButtonBox()
        save_button = QPushButton("Save to file…")
        save_button.clicked.connect(lambda: self._save_detection_report(report))
        close_button = QPushButton("Close")
        close_button.clicked.connect(viewer.reject)
        box.addButton(save_button, QDialogButtonBox.ButtonRole.ActionRole)
        box.addButton(close_button, QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(box)
        viewer.exec()

    def _save_detection_report(self, text: str) -> None:
        path = write_detection_report(text)
        showInfo(f"Report saved (nothing was changed):\n{path}", parent=self)

    def done(self, result: int) -> None:
        """Stop accepting worker callbacks once the dialog is gone."""
        self._closed = True
        self._progress_timer.stop()
        super().done(result)


def _finish_batch(col, pending, browser=None, parent=None) -> None:
    cfg, scope = pending
    # Solving runs only now, after the user agreed to Fix (QUALITY Q-C13):
    # build the full plan under the progress bar (bounded sources for a
    # scoped selection), then apply to a fixpoint (QUALITY Q-A2).
    progress = MiningApplyProgress(parent)
    decision: ApplyDecision | None = None
    early_message: str | None = None
    try:
        preview = plan_preview(
            col,
            cfg,
            list(scope),
            progress=lambda label, done, total: progress.update(label, done, total),
        )
        if preview.error or preview.plan is None:
            early_message = "\n".join(
                apply_result_lines(
                    modified=0,
                    writes=0,
                    problems=[preview.error or "could not build the plan"],
                    skipped=0,
                )
            )
            result = None
        else:
            selection = select(preview.plan, default_ops(cfg))
            meta = {
                "run": preview.plan.version,
                "kind": "batch",
                "deck": cfg.get("deck_name"),
                "scope": len(preview.scope),
                "neighbours": len(preview.neighbours),
                "rows": len(selection.rows),
                "notes": selection.notes,
                "ops": sorted({write.op for write in selection.rows}),
            }
            if not selection.rows:
                early_message = (
                    "Nothing to fix: the full plan found no safe writes in this selection."
                )
                result = None
            else:
                decision = build_batch_decision(col, preview.plan, selection.rows, cfg)
                if not decision.row_count():
                    early_message = "Nothing to fix: everything already matches."
                    result = None
                else:
                    result = apply_plan_to_fixpoint(
                        col,
                        cfg,
                        preview.scope,
                        meta,
                        first_decision=decision,
                        take_backup=False,
                        initial_records=preview.records_by_id,
                        progress=progress,
                    )
    finally:
        progress.finish()
    if result is None:
        showInfo(early_message or "Nothing to fix.", parent=parent)
        return
    assert decision is not None  # a result exists only past a built decision
    if result.modified:
        notify_collection_changed(browser=browser)
    # ``writes`` counts planned rows; with no run log the pass aborted before
    # touching SQLite, so nothing actually changed.
    wrote = result.writes if result.log_path is not None else 0
    if not wrote:
        showInfo(
            "\n".join(
                apply_result_lines(
                    modified=0,
                    writes=0,
                    problems=result.problems,
                    skipped=len(decision.skipped),
                )
            ),
            parent=parent,
        )
        return
    if result.problems:
        # Writes landed (the nothing-written case returned above): confirm
        # quietly and leave the problems in the debug console, never a modal
        # (owner decision 2026-12-15).
        print_problems(result.problems)
        if decision.skipped:
            print(
                f"Mining Fixer: {len(decision.skipped)} card(s) edited since the "
                "preview were left alone"
            )
        tooltip(apply_result_tooltip(result.modified, wrote), parent=parent)
        return
    if decision.skipped:
        showInfo(
            "\n".join(
                apply_result_lines(
                    modified=result.modified,
                    writes=wrote,
                    skipped=len(decision.skipped),
                )
            ),
            parent=parent,
        )
        return
    tooltip(apply_result_tooltip(result.modified, wrote), parent=parent)


def open_batch_dialog(scope_note_ids=None, browser=None) -> None:
    """Browser entry point for a bulk run."""
    from aqt import mw

    if mw is None or mw.col is None:
        showCritical("Open a profile first.")
        return
    if browser is None:
        try:
            from aqt import dialogs

            browser = (
                dialogs.getInstance("Browser")
                or dialogs.getInstance("EditCurrent")
                or dialogs.getInstance("NewEditCurrent")
            )
        except Exception:
            browser = None
    dialog = BatchDialog(mw.col, load_config(), scope_note_ids, browser=browser, parent=mw)
    # Shown non-modally, driven by an explicit loop — NOT dialog.exec().
    # A glance-row click opens the clicked card in the Browser beside this
    # window (QUALITY Q-A14): exec() would make the dialog modal and block
    # the Browser entirely, and hiding an exec() dialog exits its loop and
    # closes it (the first version's bug). Non-modal, the window is never
    # hidden or closed for a row click; the Browser simply comes front.
    # finished -> quit preserves the old exec() lifecycle for Apply
    # (accept) and Close (reject).
    loop = QEventLoop()
    dialog.finished.connect(loop.quit)
    dialog.show()
    loop.exec()
    if dialog.pending is not None:
        # A row click may have opened the Browser (dialog.browser) when
        # the caller had none; flush that editor before writing.
        flush_browser = dialog.browser or browser
        run_after_editor_saved(
            flush_browser,
            lambda: _finish_batch(mw.col, dialog.pending, browser=flush_browser, parent=mw),
            schedule=lambda once: QTimer.singleShot(1500, once),
        )
