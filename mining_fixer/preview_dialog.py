"""Preview dialog: show the plan, accept rows, apply them.

Qt-facing module. It never decides anything itself — the plan comes from
``plan.py`` and the re-assertion from ``applier.py`` — so what the user sees
is exactly what is written.

Planning runs on Anki's background task manager (``plan_preview_in_background``)
and the table is a ``QAbstractTableModel``, so toggling the scope checkbox does
no SQLite, MeCab or widget construction on the UI thread. Results are
coalesced and cached per scope state by :class:`mining_fixer.replan.ReplanQueue`.
"""

from __future__ import annotations

import contextlib
import queue
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from aqt.qt import (
    QAbstractItemView,
    QAbstractTableModel,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFont,
    QHeaderView,
    QLabel,
    QLineEdit,
    QModelIndex,
    QPlainTextEdit,
    QPushButton,
    QSortFilterProxyModel,
    Qt,
    QTableView,
    QTabWidget,
    QTimer,
    QVBoxLayout,
    QWidget,
    pyqtSignal,
)
from aqt.utils import showCritical, showInfo, tooltip

from .applier import ApplyDecision, run_after_editor_saved, verify_writes
from .batch import reason_text
from .collection_io import (
    MiningApplyProgress,
    Preview,
    apply_decision,
    apply_plan_to_fixpoint,
    build_decision,
    load_config,
    media_exists,
    notify_collection_changed,
    plan_preview,
    plan_preview_in_background,
    preflight_fields,
    read_state,
    write_run_log,
)
from .matching import NoteRecord
from .plan import PlannedWrite
from .replan import ReplanQueue, ReplanRequest
from .report import (
    OP_LABELS,
    apply_result_lines,
    apply_result_tooltip,
    badge_explanation,
    change_summary,
    guard_reason,
    print_problems,
    safety_label,
)

_HEADERS = ["", "card", "what changes", "status"]

#: The scope checkbox (B12), worded so the user knows exactly what it widens.
NEIGHBOUR_LABEL = "Also fix the other cards mined from the same subtitle line"

#: Muted styling for the scope and summary lines (works in both Anki themes).
_MUTED = "color: #888;"


def _top_reason(reasons: Sequence[str]) -> str:
    """The most frequent reason, for the one-line headline."""
    counts = Counter(reasons)
    return counts.most_common(1)[0][0] if counts else ""


class _ChangesModel(QAbstractTableModel):
    """One plan as model data; a reset is O(rows), never widget creation.

    Check state is data, not a ``QTableWidgetItem``: manual ticks survive every
    re-plan (``_overrides``) and the view only paints the visible rows.
    """

    checkStateChanged = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._cfg: dict = {}
        self._writes: tuple[PlannedWrite, ...] = ()
        self._checks: dict[tuple[int, str], bool] = {}
        self._overrides: dict[tuple[int, str], bool] = {}
        # Every column and tooltip is lazy: Qt asks only for the rows it
        # paints (and the tooltip under the pointer), so a large selection
        # must not pay for all of them up front.
        self._records: Mapping[int, NoteRecord] = {}
        self._cards: dict[int, str] = {}
        self._summaries: dict[int, str] = {}
        self._safety: dict[int, str] = {}
        self._check_tips: dict[int, str] = {}
        self._row_tips: dict[int, str] = {}
        self._value_tips: dict[int, str] = {}
        self._safety_tips: dict[int, str] = {}

    def set_plan(
        self,
        writes: Sequence[PlannedWrite],
        records: Mapping[int, NoteRecord],
        cfg: dict,
    ) -> None:
        self.beginResetModel()
        try:
            self._cfg = cfg
            self._writes = tuple(writes)
            self._checks = {}
            self._records = records
            self._cards = {}
            self._summaries = {}
            self._safety = {}
            self._check_tips = {}
            self._row_tips = {}
            self._value_tips = {}
            self._safety_tips = {}
            for write in self._writes:
                key = (write.note_id, write.field)
                checked = self._overrides.get(key, bool(write.default_checked))
                self._checks[key] = checked
        finally:
            self.endResetModel()

    def _card_at(self, row: int) -> str:
        cached = self._cards.get(row)
        if cached is None:
            write = self._writes[row]
            record = self._records.get(write.note_id)
            expression = record.get("Expression") if record is not None else ""
            cached = expression or f"note {write.note_id}"
            self._cards[row] = cached
        return cached

    def _summary_at(self, row: int) -> str:
        cached = self._summaries.get(row)
        if cached is None:
            cached = change_summary(self._writes[row])
            self._summaries[row] = cached
        return cached

    def _safety_at(self, row: int) -> str:
        cached = self._safety.get(row)
        if cached is None:
            cached = safety_label(self._writes[row])
            self._safety[row] = cached
        return cached

    def _check_tip_at(self, row: int) -> str:
        cached = self._check_tips.get(row)
        if cached is None:
            write = self._writes[row]
            checked = self._checks.get((write.note_id, write.field), False)
            cached = self._check_tip(write, checked)
            self._check_tips[row] = cached
        return cached

    def _row_tip_at(self, row: int) -> str:
        cached = self._row_tips.get(row)
        if cached is None:
            cached = self._row_tip(self._writes[row])
            self._row_tips[row] = cached
        return cached

    def _value_tip_at(self, row: int) -> str:
        cached = self._value_tips.get(row)
        if cached is None:
            cached = self._value_tip(self._writes[row])
            self._value_tips[row] = cached
        return cached

    def _safety_tip_at(self, row: int) -> str:
        cached = self._safety_tips.get(row)
        if cached is None:
            cached = guard_reason(self._writes[row], self._cfg)
            self._safety_tips[row] = cached
        return cached

    def _check_tip(self, write: PlannedWrite, checked: bool) -> str:
        default = bool(write.default_checked)
        reason = guard_reason(write, self._cfg)
        if checked:
            return "Checked by default" if default else f"Checked manually (originally: {reason})"
        return reason if not default else "Unchecked manually"

    def _row_tip(self, write: PlannedWrite) -> str:
        lines = [f"note {write.note_id} · {write.field}"]
        if write.source_note_id:
            lines.append(f"source: note {write.source_note_id}")
        if write.badges:
            lines.append("")
            lines.extend(f"• {badge_explanation(b)}" for b in write.badges)
        return "\n".join(lines)

    def _value_tip(self, write: PlannedWrite) -> str:
        if write.old_value:
            return "\n".join(["Before:", write.old_value, "", "After:", write.new_value])
        return "\n".join(["Adds:", write.new_value])

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: B008 - Qt signature
        return 0 if parent.isValid() else len(self._writes)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: B008 - Qt signature
        return 0 if parent.isValid() else len(_HEADERS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
            and 0 <= section < len(_HEADERS)
        ):
            return _HEADERS[section]
        return None

    def data(
        self,
        index: QModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self._writes)):
            return None
        row, column = index.row(), index.column()
        write = self._writes[row]
        if role == Qt.ItemDataRole.CheckStateRole and column == 0:
            checked = self._checks.get((write.note_id, write.field), False)
            return Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 1:
                return self._card_at(row)
            if column == 2:
                return self._summary_at(row)
            if column == 3:
                return self._safety_at(row)
            return None
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == 0:
                return self._check_tip_at(row)
            if column == 1:
                return self._row_tip_at(row)
            if column == 2:
                return self._value_tip_at(row)
            if column == 3:
                return self._safety_tip_at(row)
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() == 0:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def setData(
        self,
        index: QModelIndex,
        value: Any,
        role: int = Qt.ItemDataRole.EditRole,
    ) -> bool:
        if role != Qt.ItemDataRole.CheckStateRole or not index.isValid():
            return False
        if index.column() != 0 or not (0 <= index.row() < len(self._writes)):
            return False
        write = self._writes[index.row()]
        key = (write.note_id, write.field)
        checked = Qt.CheckState(value) == Qt.CheckState.Checked
        self._checks[key] = checked
        self._overrides[key] = checked
        self._check_tips[index.row()] = self._check_tip(write, checked)
        self.dataChanged.emit(
            index,
            index,
            [Qt.ItemDataRole.CheckStateRole, Qt.ItemDataRole.ToolTipRole],
        )
        self.checkStateChanged.emit()
        return True

    def checked_keys(self) -> list[tuple[int, str]]:
        return [key for key, checked in self._checks.items() if checked]

    def write_at(self, row: int) -> PlannedWrite:
        return self._writes[row]


class _ChangesFilter(QSortFilterProxyModel):
    """Case-insensitive substring filter over card, change, safety and badges."""

    def __init__(self) -> None:
        super().__init__()
        self._needle = ""

    def set_needle(self, text: str) -> None:
        needle = (text or "").strip().lower()
        if needle != self._needle:
            self._needle = needle
            self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent) -> bool:
        if not self._needle:
            return True
        model = self.sourceModel()
        if not isinstance(model, _ChangesModel):
            return True
        parts = []
        for column in (1, 2, 3):
            value = model.data(model.index(source_row, column), Qt.ItemDataRole.DisplayRole)
            parts.append(str(value or ""))
        write = model.write_at(source_row)
        parts.extend([write.field, str(write.note_id), " ".join(write.badges)])
        return self._needle in " ".join(parts).lower()


class PreviewDialog(QDialog):
    """The add-on's main window: one row per planned write, checked by default
    exactly as the plan says (guarded rows arrive unchecked)."""

    def __init__(
        self,
        col,
        cfg: dict | None = None,
        scope_note_ids=None,
        browser=None,
        parent: QWidget | None = None,
        reference_note_ids=None,
    ) -> None:
        super().__init__(parent)
        self.col = col
        self.cfg = dict(cfg) if cfg is not None else load_config()
        self.browser = browser
        self.scope_note_ids = list(scope_note_ids) if scope_note_ids is not None else None
        self.reference_note_ids = tuple(reference_note_ids or ())
        self.pending: tuple | None = None
        self.preview: Preview | None = None
        self.records_by_id: dict[int, NoteRecord] = {}
        self._queue: ReplanQueue[Preview] = ReplanQueue()
        self._closed = False
        self._busy = False
        self._body_built = False
        self._error_label: QLabel | None = None

        self.setWindowTitle("Mining Fixer")
        self.resize(1040, 640)
        self.root = QVBoxLayout(self)

        self.neighbour_box = QCheckBox(NEIGHBOUR_LABEL)
        self.neighbour_box.setChecked(bool(self.cfg.get("fix_neighbours", True)))
        self.neighbour_box.setToolTip(
            "Also fixes the cards mined from the same subtitle line (they share "
            "this scene's Sentence Audio), and a selected fragment's scene "
            "parent. Unticked, the same-line neighbours are left alone; "
            "same-word duplicates with an empty Definition are still fixed "
            "unless the setting is off."
        )
        self.neighbour_box.toggled.connect(self._on_scope_toggled)

        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.root.addWidget(self.body)

        self.status = QLabel("Planning…")
        self.root.addWidget(self.status)

        box = QDialogButtonBox()
        self.apply_button = QPushButton("Apply")
        self.apply_button.setDefault(True)
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self._on_apply)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.reject)
        box.addButton(self.apply_button, QDialogButtonBox.ButtonRole.AcceptRole)
        box.addButton(close_button, QDialogButtonBox.ButtonRole.RejectRole)
        self.root.addWidget(box)

        # Debounce a burst of toggles; the queue coalesces what still arrives.
        self._replan_timer = QTimer(self)
        self._replan_timer.setSingleShot(True)
        self._replan_timer.setInterval(120)
        self._replan_timer.timeout.connect(self._request_current_scope)

        # Planning progress from the QueryOp worker (enqueue there, poll
        # here), mirroring the batch dialog: a whole-deck plan shows
        # "N of M cards" instead of an endless "Planning…" (Q-P1).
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
            reference_note_ids=self.reference_note_ids or None,
        )
        if started:
            self._progress_timer.start()
            return
        # Older host or no task manager: keep the add-on working synchronously.
        try:
            extra = (
                {"reference_note_ids": self.reference_note_ids} if self.reference_note_ids else {}
            )
            preview = plan_preview(
                self.col,
                cfg,
                self.scope_note_ids,
                records=records,
                progress=self._sync_planning_progress,
                **extra,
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
        self.status.setText(f"Re-planning failed: {exc}")
        self.apply_button.setEnabled(False)

    def _poll_planning_progress(self) -> None:
        """Drain the worker's progress queue onto the status line (UI thread)."""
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
                self.status.setText(f"{label}… {done:,} of {total:,}")
            else:
                self.status.setText(f"{label}…")
        elif total:
            self.status.setText(f"Planning… {done:,} of {total:,} cards")
        else:
            self.status.setText("Planning…")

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
            self._show_error(preview.error)
            return
        if not self._body_built:
            self._build_body(preview)
        else:
            self._update_body(preview)

    def _show_error(self, message: str) -> None:
        if self._error_label is None:
            label = QLabel(message)
            label.setWordWrap(True)
            self.body_layout.addWidget(label)
            self._error_label = label
        else:
            self._error_label.setText(message)
        self.status.setText(message)
        self.apply_button.setEnabled(False)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            self.status.setText("Re-planning…")
            self.apply_button.setEnabled(False)
        else:
            self._progress_timer.stop()
            self._refresh_status()

    # --- body ---------------------------------------------------------

    def _build_body(self, preview: Preview) -> None:
        plan = preview.plan
        assert plan is not None

        self.scope_label = QLabel()
        self.scope_label.setStyleSheet(_MUTED)
        self.scope_label.setWordWrap(True)
        self.body_layout.addWidget(self.scope_label)

        self.header_label = QLabel()
        font = QFont()
        font.setBold(True)
        font.setPointSize(13)
        self.header_label.setFont(font)
        self.body_layout.addWidget(self.header_label)

        self.sub_label = QLabel()
        self.sub_label.setStyleSheet(_MUTED)
        self.sub_label.setWordWrap(True)
        self.body_layout.addWidget(self.sub_label)

        self.body_layout.addWidget(self.neighbour_box)

        self.excluded_label = QLabel()
        self.excluded_label.setWordWrap(True)
        self.excluded_label.setVisible(False)
        self.body_layout.addWidget(self.excluded_label)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._changes_page(), "Changes")
        self.reasons_view = self._text_view()
        self.tabs.addTab(self.reasons_view, "Left alone")
        self.warnings_view = self._text_view()
        self.tabs.addTab(self.warnings_view, "Warnings")
        self.body_layout.addWidget(self.tabs)

        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(130)
        self.detail.setPlaceholderText("Select a row to see the exact before and after values.")
        self.body_layout.addWidget(self.detail)

        self._body_built = True
        self._update_body(preview)

    def _changes_page(self) -> QWidget:
        page = QWidget()
        inner = QVBoxLayout(page)

        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("Filter by card, change, or status…")
        self.filter_input.setClearButtonEnabled(True)
        inner.addWidget(self.filter_input)

        self.model = _ChangesModel()
        self.proxy = _ChangesFilter()
        self.proxy.setSourceModel(self.model)
        self.filter_input.textChanged.connect(self.proxy.set_needle)
        self.model.checkStateChanged.connect(self._refresh_status)

        table = QTableView()
        table.setModel(self.proxy)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSortingEnabled(False)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        vertical = table.verticalHeader()
        assert vertical is not None
        vertical.setVisible(False)
        header = table.horizontalHeader()
        assert header is not None
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(0, 28)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        selection = table.selectionModel()
        assert selection is not None
        selection.selectionChanged.connect(self._on_selection_changed)
        self.table = table
        inner.addWidget(table)
        return page

    def _text_view(self) -> QPlainTextEdit:
        view = QPlainTextEdit()
        view.setReadOnly(True)
        return view

    def _update_body(self, preview: Preview) -> None:
        plan = preview.plan
        assert plan is not None
        if self._error_label is not None:
            self._error_label.setVisible(False)

        writes = plan.writes
        notes = len({w.note_id for w in writes})
        guarded = sum(1 for w in writes if not w.default_checked)
        self.header_label.setText(
            f"{notes} card{'s' if notes != 1 else ''} · "
            f"{len(writes)} change{'s' if len(writes) != 1 else ''}"
            if writes
            else "Nothing to fix"
        )

        parts = []
        if guarded == 1:
            parts.append("1 change needs review")
        elif guarded:
            parts.append(f"{guarded} changes need review")
        reasons = list(plan.reasons.values())
        completed = sum(1 for reason in reasons if reason == "nothing-to-fill")
        if completed:
            parts.append(f"{completed} already complete")
        left = len(reasons) - completed
        if left:
            top = _top_reason([reason for reason in reasons if reason != "nothing-to-fill"])
            parts.append(f"{left} left alone ({reason_text(top).split(' — ')[0]})")
        if plan.warnings:
            parts.append(f"{len(plan.warnings)} warning{'s' if len(plan.warnings) != 1 else ''}")
        if not parts:
            parts.append(
                "Everything safe to fix is ready to apply" if writes else "Nothing to fix here"
            )
        self.sub_label.setText(" · ".join(parts))
        self.scope_label.setText(preview.scope_label)

        self.excluded_label.setVisible(bool(preview.excluded))
        if preview.excluded:
            self.excluded_label.setText(
                f"{len(preview.excluded)} selected note(s) use a different note type "
                "and were skipped."
            )

        self.tabs.setTabText(0, f"Changes ({len(writes)})")
        self.reasons_view.setPlainText("\n".join(self._reason_lines(preview)))
        self.tabs.setTabText(1, f"Left alone ({len(plan.reasons)})")
        self.warnings_view.setPlainText("\n".join(plan.warnings))
        self.tabs.setTabText(2, f"Warnings ({len(plan.warnings)})")
        has_reasons = bool(plan.reasons)
        has_warnings = bool(plan.warnings)
        self.tabs.setTabVisible(1, has_reasons)
        self.tabs.setTabVisible(2, has_warnings)
        # Never hide the Changes table: it is the main content, and an empty
        # first tab is better than a dialog with no table at all.
        self.tabs.setVisible(bool(writes) or has_reasons or has_warnings)

        self.model.set_plan(writes, preview.records_by_id or {}, self.cfg)
        self.detail.setPlainText("")
        self._refresh_status()

    def _reason_lines(self, preview: Preview) -> list[str]:
        plan = preview.plan
        records = preview.records_by_id or {}
        assert plan is not None
        lines = []
        for note_id, reason in sorted(plan.reasons.items()):
            record = records.get(note_id)
            expression = record.get("Expression") if record is not None else ""
            lines.append(f"{expression or f'note {note_id}'} — {reason_text(reason)}")
        return lines

    # --- interaction --------------------------------------------------

    def _on_selection_changed(self, *_args) -> None:
        if not self._body_built:
            return
        selection = self.table.selectionModel()
        if selection is None:
            return
        indexes = selection.selectedRows()
        if not indexes:
            return
        source = self.proxy.mapToSource(indexes[0])
        if not source.isValid():
            return
        write = self.model.write_at(source.row())
        record = self.records_by_id.get(write.note_id)
        expression = record.get("Expression") if record is not None else ""
        lines = [
            f"{expression or f'note {write.note_id}'} · note {write.note_id}",
            f"{write.field} — {OP_LABELS.get(write.op, write.op)}",
        ]
        if write.source_note_id:
            lines.append(f"from note {write.source_note_id}")
        if write.badges:
            lines.append("")
            lines.extend(f"• {badge_explanation(badge)}" for badge in write.badges)
        lines.extend(
            [
                "",
                "Before:",
                write.old_value or "(empty)",
                "",
                "After:",
                write.new_value,
            ]
        )
        self.detail.setPlainText("\n".join(lines))

    def _refresh_status(self) -> None:
        count = len(self.model.checked_keys()) if self._body_built else 0
        self.apply_button.setText(f"Apply {count} change{'s' if count != 1 else ''}")
        self.apply_button.setEnabled(not self._busy and count > 0)
        if self._busy or not self._body_built or self.preview is None:
            return
        if self.preview.error:
            return
        if not count:
            self.status.setText("Tick the changes you want to apply.")
            return
        applied_tag = self.cfg.get("applied_tag")
        suffix = f" · fully fixed cards get “{applied_tag}”" if applied_tag else ""
        self.status.setText(f"{count} selected{suffix}")

    # --- apply --------------------------------------------------------

    def _on_apply(self) -> None:
        if self.preview is None:
            return
        plan = self.preview.plan
        if plan is None:
            return
        checked_keys = set(self.model.checked_keys())
        declined_keys = frozenset({(w.note_id, w.field) for w in plan.writes} - checked_keys)
        decision = build_decision(self.col, plan, checked_keys, self.cfg)
        if not decision.row_count() and not decision.skipped:
            showInfo("Nothing to apply: no row is selected.", parent=self)
            return
        # Nothing is written here: this slot runs inside the dialog's nested
        # event loop, and Anki's editor may still be saving. The decision is
        # handed to open_preview_dialog(), which writes after this dialog has
        # closed and the editor has flushed (see applier.run_after_editor_saved).
        self.pending = (
            decision,
            {
                "run": plan.version,
                "deck": self.cfg.get("deck_name"),
                "scope": list(self.preview.scope),
                "rows": decision.row_count(),
            },
            self.cfg,
            tuple(self.preview.scope),
            declined_keys,
            self.preview.records_by_id,
            tuple(self.preview.reference_note_ids or self.reference_note_ids),
        )
        self.accept()

    def done(self, result: int) -> None:
        """Stop accepting worker callbacks once the dialog is gone."""
        self._closed = True
        self._replan_timer.stop()
        self._progress_timer.stop()
        super().done(result)


def _finish_apply(
    col,
    decision: ApplyDecision,
    meta: dict,
    browser=None,
    parent=None,
    cfg: dict | None = None,
    scope: tuple[int, ...] = (),
    excluded_keys: frozenset[tuple[int, str]] = frozenset(),
    initial_records: Mapping[int, NoteRecord] | None = None,
    reference_note_ids: tuple[int, ...] = (),
) -> None:
    """Preflight, log, write to fixpoint, verify — outside the dialog (Q-A2/Q-A5)."""
    field_problems = preflight_fields(col, decision)
    if field_problems:
        showInfo(
            "\n".join(apply_result_lines(modified=0, writes=0, problems=field_problems)),
            parent=parent,
        )
        return
    if cfg is not None and scope:
        progress = MiningApplyProgress(parent)
        try:
            result = apply_plan_to_fixpoint(
                col,
                cfg,
                scope,
                meta,
                first_decision=decision,
                take_backup=False,
                excluded_keys=excluded_keys,
                initial_records=initial_records,
                progress=progress,
                reference_note_ids=reference_note_ids or None,
            )
        finally:
            progress.finish()
        writes = result.writes
        modified = result.modified
        log_path = result.log_path
        problems = result.problems
    else:
        # Legacy path (no cfg/scope): the decision is written as re-asserted.
        # The clean-only ``applied_tag`` belongs to the fixpoint controller.
        log_path = write_run_log(decision, meta) if decision.row_count() else None
        modified = apply_decision(col, decision)
        writes = decision.row_count()
        problems = verify_writes(
            decision,
            lambda nid: read_state(col, nid),
            media_exists=lambda name: media_exists(col, name),
        )
    if modified:
        notify_collection_changed(browser=browser)
    if problems:
        # ``writes`` counts planned rows; with no run log the pass aborted
        # before touching SQLite, so nothing actually changed.
        wrote = writes if log_path is not None else 0
        if wrote:
            # Writes landed: confirm quietly and leave the problems in the
            # debug console, never a modal (owner decision 2026-12-15).
            print_problems(problems)
            if decision.skipped:
                print(
                    f"Mining Fixer: {len(decision.skipped)} card(s) edited since the "
                    "preview were left alone"
                )
            tooltip(apply_result_tooltip(modified, wrote), parent=parent)
            return
        showInfo(
            "\n".join(
                apply_result_lines(
                    modified=modified,
                    writes=wrote,
                    problems=problems,
                    skipped=len(decision.skipped),
                )
            ),
            parent=parent,
        )
        return
    if decision.skipped:
        showInfo(
            "\n".join(
                apply_result_lines(
                    modified=modified,
                    writes=writes,
                    skipped=len(decision.skipped),
                )
            ),
            parent=parent,
        )
        return
    tooltip(apply_result_tooltip(modified, writes), parent=parent)


def apply_pending(col, pending, browser=None, parent=None) -> None:
    """Write the accepted rows once the host is quiescent.

    The editor flush comes first so a pending Browser save cannot land on top
    of the values this run writes. The 1.5 s safety net only fires if Anki
    loses the save callback (torn-down editor); the write is once-only either
    way.
    """
    reference_note_ids: tuple[int, ...] = ()
    if len(pending) == 7:
        decision, meta, cfg, scope, excluded_keys, initial_records, reference_note_ids = pending
    elif len(pending) == 6:
        decision, meta, cfg, scope, excluded_keys, initial_records = pending
    elif len(pending) == 5:
        decision, meta, cfg, scope, excluded_keys = pending
        initial_records = None
    else:
        decision, meta = pending
        cfg, scope, excluded_keys, initial_records = None, (), frozenset(), None
    run_after_editor_saved(
        browser,
        lambda: _finish_apply(
            col,
            decision,
            meta,
            browser=browser,
            parent=parent,
            cfg=cfg,
            scope=scope,
            excluded_keys=excluded_keys,
            initial_records=initial_records,
            reference_note_ids=tuple(reference_note_ids or ()),
        ),
        schedule=lambda once: QTimer.singleShot(1500, once),
    )


def open_preview_dialog(scope_note_ids=None, browser=None, reference_note_ids=None) -> None:
    """Menu entry point: preview, then apply once the dialog has closed.

    ``scope_note_ids`` is the Browser selection when called from the context
    menu; omitted, the dialog plans the newest ``preview_last_n`` notes.
    ``browser`` (when known) is used to flush its editor before writing, so a
    pending editor save cannot overwrite this run. ``reference_note_ids``
    names explicit reference notes used as window-bypassing sources.
    """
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
    dialog = PreviewDialog(
        mw.col,
        load_config(),
        scope_note_ids,
        browser=browser,
        parent=mw,
        reference_note_ids=reference_note_ids,
    )
    dialog.exec()
    if dialog.pending is not None:
        apply_pending(mw.col, dialog.pending, browser=browser, parent=mw)
