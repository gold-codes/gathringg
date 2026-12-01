import sqlite3
import pytest
from gathringg.app import create_app


def test_legacy_startup_does_not_change_schema(tmp_path):
    path = tmp_path / 'legacy.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value BLOB)')
        db.execute('CREATE TABLE registrations (ticket TEXT PRIMARY KEY, created REAL, expires REAL, status TEXT, payload BLOB)')
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match='migration'):
        create_app(path, 'test')
    assert path.read_bytes() == before
