import sqlite3
import pytest

from gathringg.app import create_app


def test_fresh_database_has_v3_schema(tmp_path):
    path = tmp_path / 'fresh.db'
    app = create_app(path, 'pass')
    app.state.db.close()
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT version FROM gathringg_schema').fetchall() == [(3,)]
        assert {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} >= {'desks_v3', 'assignments_v3'}


def test_v2_offline_upgrade_preserves_ticket_and_backup(tmp_path):
    from gathringg.migration import migrate_v2_to_v3
    path, backup = tmp_path / 'v2.db', tmp_path / 'backup.db'
    app = create_app(path, 'pass')
    app.state.db.close()
    with sqlite3.connect(path) as db:
        db.execute('DROP TABLE assignments_v3')
        db.execute('DROP TABLE desks_v3')
        db.execute('UPDATE gathringg_schema SET version=2')
        db.execute('INSERT INTO sessions_v2 VALUES (?,?,?)', ('s', 99, b'cipher'))
        db.execute('INSERT INTO tickets_v2 (session_id,ticket,created,expires,status,payload) VALUES (?,?,?,?,?,?)', ('s', 't', 1, 50, 'called', b'ciphertext'))
        before = db.execute('SELECT * FROM tickets_v2').fetchall()
    app = create_app(path, 'pass', clock=lambda: 2)
    app.state.db.close()
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT version FROM gathringg_schema').fetchall() == [(2,)]
        assert db.execute("SELECT name FROM sqlite_master WHERE name='desks_v3'").fetchone() is None
    with pytest.raises(ValueError, match='passphrase'):
        migrate_v2_to_v3(path, tmp_path / 'wrong.db', 'bad', ownership_confirmed=True)
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT version FROM gathringg_schema').fetchall() == [(2,)]
        assert db.execute('SELECT * FROM tickets_v2').fetchall() == before
    migrate_v2_to_v3(path, backup, 'pass', ownership_confirmed=True)
    with sqlite3.connect(path) as db, sqlite3.connect(backup) as copy:
        assert db.execute('SELECT version FROM gathringg_schema').fetchall() == [(3,)]
        assert copy.execute('SELECT version FROM gathringg_schema').fetchall() == [(2,)]
        assert db.execute('SELECT * FROM tickets_v2').fetchall() == copy.execute('SELECT * FROM tickets_v2').fetchall() == before
        db.execute('INSERT INTO desks_v3 VALUES (?,?,?,?)', ('s', 'd', b'encrypted', 1))
        db.execute('INSERT INTO assignments_v3 VALUES (?,?,?,?)', ('t', 's', 'd', 1))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('INSERT INTO desks_v3 VALUES (?,?,?,?)', ('s', 'd', b'other', 1))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('INSERT INTO assignments_v3 VALUES (?,?,?,?)', ('t', 's', 'd', 2))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('INSERT INTO desks_v3 VALUES (?,?,?,?)', ('s', 'other', 'plaintext', 1))
    restored = tmp_path / 'restored.db'
    with sqlite3.connect(backup) as copy, sqlite3.connect(restored) as db:
        copy.backup(db)
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert db.execute('SELECT version FROM gathringg_schema').fetchall() == [(2,)]
        assert db.execute('SELECT * FROM tickets_v2').fetchall() == before
