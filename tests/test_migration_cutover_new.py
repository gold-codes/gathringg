import base64
import json
import sqlite3
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi.testclient import TestClient
from gathringg.app import create_app


def legacy(path, with_id=True, session_id='A_' + '1' * 30):
    salt = b'0123456789abcdef'
    cipher = Fernet(base64.urlsafe_b64encode(Scrypt(salt=salt, length=32, n=2**14, r=8, p=1).derive(b'pass')))
    session = {'name': 'Synthetic', 'created': 10, 'expires': 9999999999, 'record_hours': 1, 'accepting': True, 'fields': [], 'template': 'custom'}
    if with_id:
        session['id'] = session_id
    payload = cipher.encrypt(json.dumps(session).encode())
    ticket = cipher.encrypt(b'{"name":"example"}')
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value BLOB)')
        db.execute('CREATE TABLE registrations (ticket TEXT PRIMARY KEY, created REAL, expires REAL, status TEXT, payload BLOB)')
        db.executemany('INSERT INTO meta VALUES (?,?)', [('salt', salt), ('check', cipher.encrypt(b'gathringg')), ('session', payload)])
        db.execute('INSERT INTO registrations VALUES (?,?,?,?,?)', ('ticket', 11, 9999999998, 'called', ticket))
    return session, payload, ticket


def test_legacy_startup_keeps_session_and_gates_multi_session(tmp_path):
    path = tmp_path / 'legacy.db'
    session, _, _ = legacy(path)
    app = create_app(path, 'pass', clock=lambda: 20)
    with TestClient(app) as client:
        assert client.get('/api/session').json() == session
        assert client.get('/api/sessions').status_code == 503
    app.state.db.close()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name='sessions_v2'").fetchone() is None


def test_offline_migration_preserves_ciphertext_and_metadata(tmp_path):
    from gathringg.migration import migrate
    path, backup = tmp_path / 'legacy.db', tmp_path / 'backup.db'
    session, payload, ticket = legacy(path)
    migrate(path, backup, 'pass', ownership_confirmed=True)
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT id,expires,payload FROM sessions_v2').fetchone() == (session['id'], session['expires'], payload)
        assert db.execute('SELECT session_id,ticket,created,expires,status,payload FROM tickets_v2').fetchone() == (session['id'], 'ticket', 11, 9999999998, 'called', ticket)
    with sqlite3.connect(backup) as db:
        assert db.execute("SELECT value FROM meta WHERE key='session'").fetchone()[0] == payload
    app = create_app(path, 'pass', clock=lambda: 20)
    with TestClient(app) as client:
        assert client.get('/api/sessions/' + session['id']).json()['id'] == session['id']
    app.state.db.close()


@pytest.mark.parametrize('invalid_id', ['legacy-id', 'A' * 31, 'A' * 33, 'A' * 31 + '/', 'A' * 31 + '\n', '', None, 42])
def test_invalid_existing_id_fails_without_source_mutation(tmp_path, invalid_id):
    from gathringg.migration import migrate
    path, backup = tmp_path / 'legacy.db', tmp_path / 'backup.db'
    legacy(path, session_id=invalid_id)
    before = path.read_bytes()
    with pytest.raises(ValueError, match='session ID'):
        migrate(path, backup, 'pass', ownership_confirmed=True)
    assert path.read_bytes() == before
    with sqlite3.connect(backup) as db:
        assert db.execute('SELECT count(*) FROM registrations').fetchone() == (1,)


def test_missing_id_only_reencrypts_session(tmp_path):
    from gathringg.migration import migrate
    path = tmp_path / 'legacy.db'
    _, payload, ticket = legacy(path, with_id=False)
    migrate(path, tmp_path / 'backup.db', 'pass', ownership_confirmed=True)
    with sqlite3.connect(path) as db:
        sid, encrypted = db.execute('SELECT id,payload FROM sessions_v2').fetchone()
        assert sid and encrypted != payload
        assert db.execute('SELECT payload FROM tickets_v2').fetchone()[0] == ticket
    app = create_app(path, 'pass', clock=lambda: 20)
    with TestClient(app) as client:
        assert client.get('/api/sessions/' + sid).json()['id'] == sid
    app.state.db.close()


def test_wrong_key_and_ownership_leave_source_unmodified(tmp_path):
    from gathringg.migration import migrate
    path = tmp_path / 'legacy.db'
    legacy(path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match='ownership'):
        migrate(path, tmp_path / 'no.db', 'pass')
    with pytest.raises(ValueError, match='passphrase'):
        migrate(path, tmp_path / 'backup.db', 'wrong', ownership_confirmed=True)
    assert path.read_bytes() == before


def test_active_lock_rejected(tmp_path):
    from gathringg.migration import migrate
    path = tmp_path / 'legacy.db'
    legacy(path)
    with sqlite3.connect(path) as locker:
        locker.execute('BEGIN EXCLUSIVE')
        with pytest.raises(sqlite3.OperationalError, match='locked'):
            migrate(path, tmp_path / 'backup.db', 'pass', ownership_confirmed=True)


def test_sql_failure_rolls_back_all_cutover_changes(tmp_path):
    from gathringg.migration import migrate
    path = tmp_path / 'legacy.db'
    _, payload, _ = legacy(path)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TRIGGER stop_cutover BEFORE DELETE ON registrations BEGIN SELECT RAISE(ABORT, 'injected'); END")
    with pytest.raises(sqlite3.IntegrityError, match='injected'):
        migrate(path, tmp_path / 'backup.db', 'pass', ownership_confirmed=True)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name='sessions_v2'").fetchone() is None
        assert db.execute("SELECT value FROM meta WHERE key='session'").fetchone()[0] == payload
        assert db.execute('SELECT count(*) FROM registrations').fetchone() == (1,)
