import asyncio
import logging
import sqlite3

from fastapi.testclient import TestClient
import pytest

import gathringg.app as module


def test_background_expiry_failure_is_logged_and_retried(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(module, 'CLEANUP_INTERVAL', 0.01, raising=False)
    now = [1000.0]
    app = module.create_app(tmp_path / 'data.sqlite', 'test password', clock=lambda: now[0])
    db = app.state.db
    client = TestClient(app)
    client.headers['x-host-token'] = client.post('/api/host/login', json={'password': 'test password'}).json()['token']
    client.post('/api/session', json={'name': 'Example', 'template': 'general'})
    client.post('/api/register', json={'answers': {'name': 'Private'}})
    db.execute("CREATE TRIGGER fail_expiry BEFORE DELETE ON meta WHEN OLD.key='session' BEGIN SELECT RAISE(ABORT, 'private detail'); END")
    db.commit()
    now[0] += 86400

    async def exercise():
        with caplog.at_level(logging.ERROR):
            async with app.router.lifespan_context(app):
                for _ in range(100):
                    if caplog.records:
                        break
                    await asyncio.sleep(0.01)
                assert caplog.records, 'expiry failure was not logged'
                assert db.execute('SELECT count(*) FROM registrations').fetchone()[0] == 1
                db.execute('DROP TRIGGER fail_expiry')
                db.commit()
                for _ in range(100):
                    if db.execute('SELECT count(*) FROM registrations').fetchone()[0] == 0:
                        break
                    await asyncio.sleep(0.01)
                assert db.execute('SELECT count(*) FROM registrations').fetchone()[0] == 0
        assert 'private detail' not in caplog.text

    asyncio.run(exercise())


def test_shutdown_restart_preserves_encrypted_records_then_expires_them(tmp_path):
    path = tmp_path / 'data.sqlite'
    now = [1000.0]
    app = module.create_app(path, 'test password', clock=lambda: now[0])
    with TestClient(app) as client:
        client.headers['x-host-token'] = client.post('/api/host/login', json={'password': 'test password'}).json()['token']
        assert client.post('/api/session', json={'name': 'Example', 'template': 'general'}).status_code == 200
        ticket = client.post('/api/register', json={'answers': {'name': 'Private'}}).json()['ticket']
    assert b'Private' not in path.read_bytes()
    restarted = module.create_app(path, 'test password', clock=lambda: now[0])
    with TestClient(restarted) as client:
        assert client.get('/api/ticket/' + ticket).status_code == 200
    now[0] += 86400
    expired = module.create_app(path, 'test password', clock=lambda: now[0])
    with TestClient(expired) as client:
        assert client.get('/api/ticket/' + ticket).status_code == 404
        assert expired.state.db.execute('SELECT count(*) FROM registrations').fetchone()[0] == 0


def test_startup_expiry_failure_closes_connection(tmp_path, monkeypatch):
    path = tmp_path / 'data.sqlite'
    now = [1000.0]
    app = module.create_app(path, 'test password', clock=lambda: now[0])
    client = TestClient(app)
    client.headers['x-host-token'] = client.post('/api/host/login', json={'password': 'test password'}).json()['token']
    client.post('/api/session', json={'name': 'Example', 'template': 'general'})
    app.state.db.execute("CREATE TRIGGER fail_expiry BEFORE DELETE ON meta WHEN OLD.key='session' BEGIN SELECT RAISE(ABORT, 'blocked'); END")
    app.state.db.commit()
    app.state.db.close()
    now[0] += 86400
    real_connect = sqlite3.connect
    connections = []

    def connect(*args, **kwargs):
        connection = real_connect(*args, **kwargs)
        connections.append(connection)
        return connection

    monkeypatch.setattr(module.sqlite3, 'connect', connect)
    with pytest.raises(sqlite3.IntegrityError):
        module.create_app(path, 'test password', clock=lambda: now[0])
    with pytest.raises(sqlite3.ProgrammingError, match='closed'):
        connections[0].execute('SELECT 1')


@pytest.mark.parametrize('failure', ['schema', 'kdf'])
def test_initialization_failure_closes_connection(tmp_path, monkeypatch, failure):
    path = tmp_path / 'data.sqlite'
    if failure == 'schema':
        db = sqlite3.connect(path)
        try:
            db.execute('CREATE TABLE meta (wrong_column TEXT)')
            db.commit()
        finally:
            db.close()
    else:
        def fail_kdf(**kwargs):
            raise RuntimeError('KDF failed')
        monkeypatch.setattr(module, 'Scrypt', fail_kdf)
    connections = []
    connect = sqlite3.connect
    def tracked_connect(*args, **kwargs):
        db = connect(*args, **kwargs)
        connections.append(db)
        return db
    monkeypatch.setattr(module.sqlite3, 'connect', tracked_connect)
    with pytest.raises((sqlite3.OperationalError, RuntimeError)):
        module.create_app(path, 'test password')
    with pytest.raises(sqlite3.ProgrammingError, match='closed'):
        connections[0].execute('SELECT 1')
