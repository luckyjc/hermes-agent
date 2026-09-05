import os
import stat
from contextlib import contextmanager

import pytest

import hermes_state
from hermes_state import SessionDB


pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX file mode semantics")


@contextmanager
def _umask(mask):
    previous = os.umask(mask)
    try:
        yield
    finally:
        os.umask(previous)


def _paths(db_path):
    return tuple(db_path.with_name(db_path.name + suffix) for suffix in ("", "-wal", "-shm"))


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def _force_wal(monkeypatch):
    monkeypatch.setattr(hermes_state, "is_sqlite_wal_reset_vulnerable", lambda *_: False)
    monkeypatch.setattr(hermes_state, "resolve_journal_mode", lambda: "wal")


def test_new_session_state_files_are_private(tmp_path, monkeypatch):
    _force_wal(monkeypatch)
    db_path = tmp_path / "state.db"

    with _umask(0o022):
        db = SessionDB(db_path=db_path)
    try:
        db.create_session("s1", source="cli")
        assert db._wal_active
        assert [(path.name, _mode(path)) for path in _paths(db_path)] == [
            ("state.db", 0o600),
            ("state.db-wal", 0o600),
            ("state.db-shm", 0o600),
        ]
    finally:
        db.close()


def test_existing_session_state_files_are_hardened(tmp_path, monkeypatch):
    _force_wal(monkeypatch)
    db_path = tmp_path / "state.db"
    db = SessionDB(db_path=db_path)
    db.create_session("s1", source="cli")
    paths = _paths(db_path)
    for path in paths:
        os.chmod(path, 0o644)
    db.close()

    reopened = SessionDB(db_path=db_path)
    try:
        assert [_mode(path) for path in paths] == [0o600, 0o600, 0o600]
        reopened.append_message("s1", "user", "still writable")
        assert reopened.get_messages("s1")[-1]["content"] == "still writable"
    finally:
        reopened.close()


def test_session_state_hardening_fails_closed_on_chmod_error(tmp_path, monkeypatch):
    db_path = tmp_path / "state.db"
    db = SessionDB(db_path=db_path)
    db.close()
    os.chmod(db_path, 0o644)
    real_chmod = os.chmod

    def deny(path, mode, **kwargs):
        if os.fspath(path) == os.fspath(db_path):
            raise PermissionError("denied by test")
        return real_chmod(path, mode, **kwargs)

    monkeypatch.setattr(os, "chmod", deny)
    with pytest.raises(PermissionError, match="state.db.*0600"):
        SessionDB(db_path=db_path)


def test_session_state_hardening_verifies_the_result(tmp_path, monkeypatch):
    db_path = tmp_path / "state.db"
    db = SessionDB(db_path=db_path)
    db.close()
    os.chmod(db_path, 0o644)
    real_chmod = os.chmod

    def no_op(path, mode, **kwargs):
        if os.fspath(path) == os.fspath(db_path):
            return None
        return real_chmod(path, mode, **kwargs)

    monkeypatch.setattr(os, "chmod", no_op)
    with pytest.raises(PermissionError, match="state.db.*0644"):
        SessionDB(db_path=db_path)
