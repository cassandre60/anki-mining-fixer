"""Batch dialog: one screen, one button — everything fixable gets fixed.

The policy (what may be written, and which guards block it) lives in
``batch.py``; the dialog reports what will happen, what was left alone, and
applies it. There are no options to tick: every dimension the config enables
runs in one pass, in the enforced order (a sentence is cleaned before its
furigana is regenerated — `plan.py` feeds the post-write sentence to the
reading engine). The config keys remain the escape hatch for anyone who
wants a dimension off; the window itself stays out of the way.

Planning runs on Anki's background task manager and is coalesced/cached per
scope state, so the neighbour checkbox never blocks the UI thread.

Every glance-list row carries its note id: clicking a row opens that card
in the Browser so it can be seen firsthand before a bulk run is committed
(QUALITY Q-A14). The window therefore runs non-modal (see
``open_batch_dialog``): it hides while the Browser is open and returns
when the Browser closes, which an ``exec()`` dialog cannot do — hiding
one exits its event loop and closes it. Opening a card writes nothing.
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
from .batch import BatchSelection, default_ops, select
from .collection_io import (
    MiningApplyProgress,
    Preview,
    apply_plan_to_fixpoint,
    build_batch_decision,
    load_config,
    notify_collection_changed,
    open_note_in_browser,
    plan_preview,
    plan_preview_in_background,
    write_dry_run,
)
from .matching import NoteRecord
from .replan import ReplanQueue, ReplanRequest
from .report import (
    GLANCE_LIMIT,
    apply_result_lines,
    apply_result_tooltip,
    change_lines_with_notes,
    op_breakdown,
    render_batch_summary,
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
        self.preview: Preview | None = None
        self.records_by_id: dict[int, NoteRecord] = {}
        self.pending: (
            tuple[
                ApplyDecision,
                dict,
                dict,
                tuple[int, ...],
                dict[int, NoteRecord] | None,
            ]
            | None
        ) = None
        self._left_total = 0
        #: The Browser a clicked row opened, while this dialog waits hidden
        #: for it to close (see ``_on_row_clicked``).
        self._open_browser: object | None = None
        self._scope_label = ""
        self._queue: ReplanQueue[Preview] = ReplanQueue()
        self._closed = False
        self._busy = False

        self.setWindowTitle("Mining Fixer")
        self.resize(720, 560)
        layout = QVBoxLayout(self)

        title = QLabel("Planning…")
        font = QFont()
        font.setBold(True)
        font.setPointSize(13)
        title.setFont(font)
        self.title = title
        layout.addWidget(title)

        self.summary = QLabel("Reading the collection…")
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
            "setting is off."
        )
        self.neighbour_box.toggled.connect(self._on_scope_toggled)
        layout.addWidget(self.neighbour_box)

        self.changes_label = QLabel("What will change — click a card to see it in the Browser")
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

        self._replan_timer = QTimer(self)
        self._replan_timer.setSingleShot(True)
        self._replan_timer.setInterval(120)
        self._replan_timer.timeout.connect(self._request_current_scope)

        # While a clicked card is open in the Browser this dialog is hidden;
        # this timer notices the Browser closing (its DialogManager entry
        # clears) and brings the dialog back. Polling a dict lookup every
        # 200 ms is cheaper than tracking the Browser's close lifecycle.
        self._browser_return_timer = QTimer(self)
        self._browser_return_timer.setInterval(200)
        self._browser_return_timer.timeout.connect(self._maybe_return_from_browser)

        # Planning progress from the QueryOp worker thread: its callback
        # only enqueues (thread-safe, no Qt), this timer drains the newest
        # entry onto the label. A whole-deck plan runs for tens of seconds;
        # without this the window said "Planning…" and nothing more (Q-P1).
        self._progress_queue: queue.SimpleQueue[tuple[int, str, int, int]] = queue.SimpleQueue()
        self._progress_token = -1
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(200)
        self._progress_timer.timeout.connect(self._poll_planning_progress)

        self._request_scope(bool(self.cfg.get("fix_neighbours", True)))

    # --- planning -----------------------------------------------------

    def _on_scope_toggled(self, checked: bool) -> None:
        """React to the checkbox immediately; the plan itself runs off-thread."""
        self.cfg = {**self.cfg, "fix_neighbours": bool(checked)}
        self._set_busy(True)
        self._replan_timer.start()

    def _request_current_scope(self) -> None:
        self._request_scope(bool(self.neighbour_box.isChecked()))

    def _request_scope(self, state: bool) -> None:
        request = self._queue.request(state)
        if request.cached is not None:
            self._adopt(request.cached, state)
            self._set_busy(False)
            return
        if not request.start:
            self._set_busy(True)
            return
        self._start_worker(request)

    def _start_worker(self, request: ReplanRequest[Preview]) -> None:
        self._set_busy(True)
        cfg = {**self.cfg, "fix_neighbours": request.state}
        records = list(self.records_by_id.values()) if self.records_by_id else None
        token = request.token
        self._progress_token = token

        def worker_progress(label: str, done: int, total: int) -> None:
            # Runs on the QueryOp worker thread: enqueue only, never touch Qt.
            self._progress_queue.put((token, label, done, total))

        started = plan_preview_in_background(
            self,
            cfg,
            self.scope_note_ids,
            records,
            lambda preview: self._worker_done(request, preview),
            lambda exc: self._worker_failed(request, exc),
            progress=worker_progress,
        )
        if started:
            self._progress_timer.start()
            return
        try:
            preview = plan_preview(
                self.col,
                cfg,
                self.scope_note_ids,
                records=records,
                progress=self._sync_planning_progress,
            )
        except Exception as exc:
            self._worker_failed(request, exc)
            return
        self._worker_done(request, preview)

    def _worker_done(self, request: ReplanRequest[Preview], preview: Preview) -> None:
        if self._closed:
            return
        shown, following = self._queue.finish(request.token, request.state, preview)
        if shown is not None:
            self._adopt(shown, request.state)
        if following is not None:
            self._start_worker(following)
        else:
            self._set_busy(False)

    def _worker_failed(self, request: ReplanRequest[Preview], exc: Exception) -> None:
        if self._closed:
            return
        following = self._queue.fail(request.token, request.state)
        if following is not None:
            self._start_worker(following)
            return
        if self.preview is not None and not self.preview.error and not self._busy:
            # A cached plan for the newest state is already on screen; this
            # failed run was superseded, so keep showing it.
            self._set_busy(False)
            return
        self._set_busy(False)
        self.summary.setText(f"Re-planning failed: {exc}")
        self.apply_button.setEnabled(False)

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

    def _adopt(self, preview: Preview, state: bool) -> None:
        self.preview = preview
        self.cfg = {**self.cfg, "fix_neighbours": state}
        if preview.records_by_id:
            self.records_by_id = preview.records_by_id
        if preview.error:
            self.title.setText("Mining Fixer")
            self.summary.setText(preview.error)
            self.apply_button.setEnabled(False)
            self.preview_button.setEnabled(False)
            self.changes_label.setVisible(False)
            self.changes_list.setVisible(False)
            self.left_button.setVisible(False)
            self.left_list.setVisible(False)
            return
        self._scope_label = preview.scope_label
        self.preview_button.setEnabled(True)
        self._refresh()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            self.summary.setText("Re-planning…")
            self.apply_button.setEnabled(False)
        else:
            self._progress_timer.stop()
            self._refresh()

    # --- state --------------------------------------------------------

    def _selection(self) -> BatchSelection:
        assert self.preview is not None
        plan = self.preview.plan
        assert plan is not None
        return select(plan, default_ops(self.cfg))

    def _meta(self, selection: BatchSelection) -> dict:
        assert self.preview is not None
        plan = self.preview.plan
        assert plan is not None
        return {
            "run": plan.version,
            "kind": "batch",
            "deck": self.cfg.get("deck_name"),
            "scope": len(self.preview.scope),
            "neighbours": len(self.preview.neighbours),
            "rows": len(selection.rows),
            "notes": selection.notes,
            "ops": sorted({write.op for write in selection.rows}),
        }

    def _refresh(self) -> None:
        if self.preview is None or self.preview.error:
            return
        selection = self._selection()
        rows = selection.rows
        if selection.field_notes:
            noun = "card" if selection.field_notes == 1 else "cards"
            self.title.setText(f"Fix {selection.field_notes} {noun}")
        elif selection.notes:
            noun = "card" if selection.notes == 1 else "cards"
            self.title.setText(f"Update tags on {selection.notes} {noun}")
        else:
            self.title.setText("Nothing to fix")

        parts = [self._scope_label] if self._scope_label else []
        breakdown = op_breakdown(selection)
        if breakdown:
            noun = "change" if len(rows) == 1 else "changes"
            parts.append(f"{len(rows)} {noun}: {breakdown}")
        if selection.untouched:
            parts.append(f"{selection.untouched} already complete")
        if selection.left_alone:
            parts.append(f"{len(selection.left_alone)} left alone")
        if not rows:
            parts.append("Everything in scope is already complete")
        self.summary.setText(" · ".join(parts))

        self.changes_label.setVisible(bool(rows))
        self.changes_list.setVisible(bool(rows))
        self.changes_list.clear()
        for note_id, line in change_lines_with_notes(selection, self.preview.records_by_id or {}):
            row_item = QListWidgetItem(line)
            if note_id is not None:
                row_item.setData(Qt.ItemDataRole.UserRole, note_id)
                row_item.setToolTip(_OPEN_CARD_HINT)
            self.changes_list.addItem(row_item)

        records = self.preview.records_by_id or {}
        left_alone = selection.left_alone
        self.left_button.setText(f"Show what was left alone ({len(left_alone)})")
        self.left_button.setVisible(bool(left_alone))
        self._left_total = len(left_alone)
        self.left_list.clear()
        for left in left_alone[:GLANCE_LIMIT]:
            record = records.get(left.note_id)
            expression = record.get("Expression") if record is not None else ""
            row_item = QListWidgetItem(f"{expression or left.note_id} — {left.reason}")
            row_item.setData(Qt.ItemDataRole.UserRole, left.note_id)
            row_item.setToolTip(_OPEN_CARD_HINT)
            self.left_list.addItem(row_item)
        if len(left_alone) > GLANCE_LIMIT:
            self.left_list.addItem(
                QListWidgetItem(
                    f"… and {len(left_alone) - GLANCE_LIMIT} more — the report has the full list"
                )
            )

        target_count = selection.field_notes or selection.notes
        noun = "card" if target_count == 1 else "cards"
        self.apply_button.setText(
            f"Fix {target_count} {noun}"
            if selection.field_notes
            else f"Add tags to {target_count} {noun}"
        )
        self.apply_button.setEnabled(not self._busy and bool(selection.rows))

    def _toggle_left_alone(self) -> None:
        self._toggle(self.left_button, self.left_list, self._left_total, "what was left alone")

    def _toggle(self, button: QPushButton, view: QListWidget, total: int, noun: str) -> None:
        visible = not view.isVisible()
        view.setVisible(visible)
        # The widget's own count is capped, so the real total travels with it.
        button.setText(f"{'Hide' if visible else 'Show'} {noun} ({total})")

    # --- actions ------------------------------------------------------

    def _on_row_clicked(self, row_item: QListWidgetItem) -> None:
        """Open the clicked row's card in the Browser, firsthand.

        The window runs non-modal (see ``open_batch_dialog``) precisely so
        it can do this: it hides — widget, lists and plan state survive —
        and ``_maybe_return_from_browser`` shows it again once the Browser
        closes. (An ``exec()`` dialog would exit its loop on hide and be
        gone for good; that was the first version's bug.) Nothing is
        written here: inspecting a card (even editing it in the Browser)
        cannot stale-proof the run,
        because Apply re-asserts every row against the live collection.
        The "… and N more" overflow rows carry no note id and do nothing.
        """
        note_id = row_item.data(Qt.ItemDataRole.UserRole)
        if (
            not isinstance(note_id, int)
            or isinstance(note_id, bool)
            or self._open_browser is not None
            or self._closed
        ):
            return
        browser = open_note_in_browser(self.col, note_id)
        if browser is None:
            showInfo(f"Could not open card {note_id} in the Browser.", parent=self)
            return
        self.browser = browser
        self._open_browser = browser
        self.hide()
        self._browser_return_timer.start()

    def _maybe_return_from_browser(self) -> None:
        """Show the dialog again once the Browser it opened has closed."""
        if self._open_browser is None:
            self._browser_return_timer.stop()
            return
        try:
            from aqt import dialogs

            current = dialogs.getInstance("Browser")
        except Exception:
            return
        if current is self._open_browser:
            return
        if self.browser is self._open_browser:
            # The closed Browser's Qt wrapper is deleted soon after; drop
            # the reference so the Apply flush cannot chase it.
            self.browser = None
        self._open_browser = None
        self._browser_return_timer.stop()
        if not self._closed:
            self.show()
            with contextlib.suppress(Exception):
                self.raise_()
                self.activateWindow()

    def _on_apply(self) -> None:
        if self.preview is None:
            return
        plan = self.preview.plan
        if plan is None:
            return
        selection = self._selection()
        if not selection.rows:
            showInfo("Nothing to fix in this selection.", parent=self)
            return
        decision = build_batch_decision(self.col, plan, selection.rows, self.cfg)
        if not decision.row_count():
            showInfo("Nothing to fix: everything already matches.", parent=self)
            return
        self.pending = (
            decision,
            self._meta(selection),
            self.cfg,
            tuple(self.preview.scope),
            self.preview.records_by_id,
        )
        self.accept()

    def _on_view_report(self) -> None:
        """The full preview report inside Anki — no file trip required.

        Nothing here writes to the collection; the file copy is an explicit
        save inside the viewer.
        """
        if self.preview is None:
            return
        plan = self.preview.plan
        if plan is None:
            return
        selection = self._selection()
        meta = self._meta(selection)
        report = render_batch_summary(plan, self.preview.records_by_id or {}, selection, meta)

        viewer = QDialog(self)
        viewer.setWindowTitle("Mining Fixer — preview report (nothing was changed)")
        viewer.resize(780, 620)
        layout = QVBoxLayout(viewer)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        view.setPlainText(report)
        layout.addWidget(view)
        box = QDialogButtonBox()
        save_button = QPushButton("Save to file…")
        save_button.clicked.connect(lambda: self._save_report(selection, meta))
        close_button = QPushButton("Close")
        close_button.clicked.connect(viewer.reject)
        box.addButton(save_button, QDialogButtonBox.ButtonRole.ActionRole)
        box.addButton(close_button, QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(box)
        viewer.exec()

    def _save_report(self, selection, meta: dict) -> None:
        if self.preview is None:
            return
        plan = self.preview.plan
        if plan is None:
            return
        path = write_dry_run(plan, self.preview.records_by_id or {}, selection, meta)
        showInfo(f"Report saved (nothing was changed):\n{path}", parent=self)

    def done(self, result: int) -> None:
        """Stop accepting worker callbacks once the dialog is gone."""
        self._closed = True
        self._replan_timer.stop()
        self._progress_timer.stop()
        self._browser_return_timer.stop()
        super().done(result)


def _finish_batch(col, pending, browser=None, parent=None) -> None:
    if len(pending) == 5:
        decision, meta, cfg, scope, initial_records = pending
    else:
        decision, meta, cfg, scope = pending
        initial_records = None
    # One Apply is the whole fix (QUALITY Q-A2): keep re-planning on the real
    # post-write state until a pass writes nothing, then report the total.
    progress = MiningApplyProgress(parent)
    try:
        result = apply_plan_to_fixpoint(
            col,
            cfg,
            scope,
            meta,
            first_decision=decision,
            take_backup=False,
            initial_records=initial_records,
            progress=progress,
        )
    finally:
        progress.finish()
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
    if result.problems or decision.skipped:
        showInfo(
            "\n".join(
                apply_result_lines(
                    modified=result.modified,
                    writes=wrote,
                    problems=result.problems,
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
    # exec() exits its event loop as soon as the dialog is hidden, and
    # hiding is how a glance-row click parks this window while the clicked
    # card is open in the Browser (QUALITY Q-A14); with exec() the window
    # closed for good on the first row click. finished -> quit preserves
    # the old exec() lifecycle for Apply (accept) and Close (reject).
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
