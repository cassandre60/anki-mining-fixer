"""``open_note_in_browser``: a glance-list click opens that card in the Browser.

The batch dialog's rows carry a note id; clicking one must land in Anki's
Browser on that note's first card (its editor shows the card firsthand),
reusing an open Browser through the same ``DialogManager.open`` entry point
``mw.onBrowse`` uses. Nothing is written. Stubbed ``aqt``/``anki`` only —
no Qt widgets are built (the repository never starts a GUI in tests).
"""

from __future__ import annotations

import importlib
import sys
import types
from typing import Any
from unittest.mock import MagicMock

import pytest


class _FakeSearchNode:
    """The slice of ``anki.collection.SearchNode`` the helper builds."""

    class IdList:
        def __init__(self, ids=None) -> None:
            self.ids = list(ids or [])

    def __init__(self, nids=None) -> None:
        self.nids = nids


@pytest.fixture
def host(monkeypatch):
    for name in [n for n in list(sys.modules) if n == "aqt" or n.startswith("aqt.")]:
        del sys.modules[name]

    card = types.SimpleNamespace(id=99)
    note = types.SimpleNamespace(id=123, card_ids=lambda: [99], cards=lambda: [card])
    col = types.SimpleNamespace(
        get_note=MagicMock(return_value=note),
        get_card=MagicMock(return_value=card),
    )

    browser = types.SimpleNamespace()
    dialogs = types.SimpleNamespace(open=MagicMock(return_value=browser))
    aqt: Any = types.ModuleType("aqt")
    aqt.mw = types.SimpleNamespace(col=col)
    aqt.dialogs = dialogs
    monkeypatch.setitem(sys.modules, "aqt", aqt)

    anki: Any = types.ModuleType("anki")
    anki_collection: Any = types.ModuleType("anki.collection")
    anki_collection.SearchNode = _FakeSearchNode
    anki.collection = anki_collection
    monkeypatch.setitem(sys.modules, "anki", anki)
    monkeypatch.setitem(sys.modules, "anki.collection", anki_collection)

    sys.modules.pop("mining_fixer.collection_io", None)
    module = importlib.import_module("mining_fixer.collection_io")
    yield module, aqt, col, note, card, browser
    sys.modules.pop("mining_fixer.collection_io", None)


def test_opens_the_browser_on_the_notes_first_card(host):
    module, aqt, col, _note, card, browser = host

    assert module.open_note_in_browser(col, 123) is browser

    col.get_note.assert_called_once_with(123)
    col.get_card.assert_called_once_with(99)
    aqt.dialogs.open.assert_called_once()
    name, mw = aqt.dialogs.open.call_args.args
    kwargs = aqt.dialogs.open.call_args.kwargs
    assert name == "Browser"
    assert mw is aqt.mw
    assert kwargs["card"] is card
    (search,) = kwargs["search"]
    assert isinstance(search, _FakeSearchNode)
    assert search.nids is not None
    assert search.nids.ids == [123]


def test_a_note_without_cards_still_opens_on_its_nid_search(host):
    module, aqt, col, note, _card, browser = host
    note.card_ids = lambda: []
    note.cards = lambda: []

    assert module.open_note_in_browser(col, 123) is browser

    kwargs = aqt.dialogs.open.call_args.kwargs
    assert kwargs["card"] is None
    assert kwargs["search"][0].nids.ids == [123]


def test_a_missing_note_opens_nothing(host):
    module, aqt, col, _note, _card, _browser = host
    col.get_note = MagicMock(side_effect=KeyError("gone"))

    assert module.open_note_in_browser(col, 123) is None
    aqt.dialogs.open.assert_not_called()


def test_no_main_window_opens_nothing(host, monkeypatch):
    module, aqt, col, _note, _card, _browser = host
    monkeypatch.setattr(module, "mw", None)

    assert module.open_note_in_browser(col, 123) is None
    aqt.dialogs.open.assert_not_called()


def test_a_failed_browser_open_is_reported_not_raised(host):
    module, aqt, col, _note, _card, _browser = host
    aqt.dialogs.open = MagicMock(side_effect=RuntimeError("no gui"))

    assert module.open_note_in_browser(col, 123) is None
