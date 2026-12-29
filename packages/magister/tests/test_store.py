from __future__ import annotations

from pathlib import Path

import pytest

from magister.store import Status, Store, StoreError


def _store(tmp_path: Path) -> Store:
    return Store(tmp_path / "db" / "magister.db")


def test_create_refuses_duplicates_and_busy(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.create("P-1", "p-1", "feat/p-1", "c", "t")
    with pytest.raises(StoreError, match="already"):
        store.create("P-1", "p-1", "feat/p-1", "c", "t")
    with pytest.raises(StoreError, match="busy"):
        store.create("P-2", "p-2", "feat/p-2", "c", "t")
    store.update("P-1", status=Status.PR_OPEN)
    store.create("P-2", "p-2", "feat/p-2", "c", "t")
    assert [s.ticket_id for s in store.all()] == ["P-1", "P-2"]


def test_update_rejects_unknown_fields(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.create("P-1", "p-1", "feat/p-1", "c", "t")
    with pytest.raises(StoreError):
        store.update("P-1", session_id="x")
    with pytest.raises(StoreError):
        store.update("P-9", status=Status.FAILED)


def test_journal_and_meta_survive_reopen(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.begin("k", "P-1")
    assert store.operation("k") == ("started", None)
    store.finish("k", {"sha": "a"})
    store.set_meta("cursor", "42")
    store.close()
    again = _store(tmp_path)
    assert again.operation("k") == ("done", {"sha": "a"})
    assert again.meta("cursor") == "42"
    assert again.operation("missing") is None
