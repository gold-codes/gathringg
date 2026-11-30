from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi.testclient import TestClient
import gathringg.app as module


def test_expiry_during_registration_never_keeps_record(tmp_path, monkeypatch):
    now = [1000.0]
    app = module.create_app(
        tmp_path / 'test.sqlite', 'test password', clock=lambda: now[0]
    )
    client = TestClient(app)
    client.headers['x-host-token'] = client.post(
        '/api/host/login', json={'password': 'test password'}
    ).json()['token']
    assert (
        client.post(
            '/api/session',
            json={'name': 'Event', 'template': 'general', 'database_hours': 24},
        ).status_code
        == 200
    )
    entered, release = Event(), Event()
    original = module.validate_answers

    def pause(fields, answers):
        entered.set()
        assert release.wait(5)
        original(fields, answers)

    monkeypatch.setattr(module, 'validate_answers', pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            client.post, '/api/register', json={'answers': {'name': 'Alice'}}
        )
        assert entered.wait(5)
        now[0] += 86400
        release.set()
        assert future.result(timeout=5).status_code == 409
    assert client.get('/api/session').json() is None
    assert client.get('/api/registrations').json() == []
    app.state.db.close()


def test_failed_session_delete_rolls_back_all_changes(tmp_path):
    import sqlite3
    import pytest

    app = module.create_app(tmp_path / 'test.sqlite', 'test password')
    client = TestClient(app)
    client.headers['x-host-token'] = client.post(
        '/api/host/login', json={'password': 'test password'}
    ).json()['token']
    assert (
        client.post(
            '/api/session', json={'name': 'Event', 'template': 'general'}
        ).status_code
        == 200
    )
    assert (
        client.post('/api/register', json={'answers': {'name': 'Alice'}}).status_code
        == 200
    )
    app.state.db.execute(
        "CREATE TRIGGER fail_delete BEFORE DELETE ON meta WHEN OLD.key='session' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
    )
    app.state.db.commit()
    with pytest.raises(sqlite3.IntegrityError):
        client.delete('/api/session')
    app.state.db.execute('DROP TRIGGER fail_delete')
    app.state.db.commit()
    assert len(client.get('/api/registrations').json()) == 1
    app.state.db.close()


def test_parallel_registrations_are_durable_and_positions_unique(tmp_path):
    app = module.create_app(
        tmp_path / 'test.sqlite', 'test password', clock=lambda: 1000.0
    )
    client = TestClient(app)
    client.headers['x-host-token'] = client.post(
        '/api/host/login', json={'password': 'test password'}
    ).json()['token']
    assert (
        client.post(
            '/api/session', json={'name': 'Event', 'template': 'general'}
        ).status_code
        == 200
    )
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(
            pool.map(
                lambda n: client.post(
                    '/api/register', json={'answers': {'name': str(n)}}
                ),
                range(24),
            )
        )
    assert all(r.status_code == 200 for r in responses)
    tickets = [r.json()['ticket'] for r in responses]
    assert len(client.get('/api/registrations').json()) == 24
    assert sorted(
        client.get('/api/ticket/' + t).json()['position'] for t in tickets
    ) == list(range(1, 25))
    app.state.db.close()
