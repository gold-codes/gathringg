from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi.testclient import TestClient
import gathringg.app as module


def setup(tmp_path, clock=lambda: 1000.0):
    app = module.create_app(tmp_path / 'test.sqlite', 'test password', clock=clock)
    client = TestClient(app)
    client.headers['x-host-token'] = client.post(
        '/api/host/login', json={'password': 'test password'}
    ).json()['token']
    assert (
        client.post(
            '/api/session', json={'name': 'Test', 'template': 'general'}
        ).status_code
        == 200
    )
    return app, client


def test_register_and_end_session_do_not_create_orphans(tmp_path, monkeypatch):
    app, client = setup(tmp_path)
    entered, release = Event(), Event()
    original = module.validate_answers

    def pause(fields, answers):
        entered.set()
        assert release.wait(5)
        return original(fields, answers)

    monkeypatch.setattr(module, 'validate_answers', pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        registering = pool.submit(
            client.post, '/api/register', json={'answers': {'name': 'Alice'}}
        )
        assert entered.wait(5)
        ending = pool.submit(client.delete, '/api/session')
        # Give an unlocked delete time to complete before registration resumes.
        from concurrent.futures import wait

        wait([ending], timeout=0.5)
        release.set()
        assert registering.result(timeout=5).status_code in (200, 409)
        assert ending.result(timeout=5).status_code == 200
    assert client.get('/api/session').json() is None
    assert client.get('/api/registrations').json() == []
    app.state.db.close()


def test_queue_positions_with_identical_timestamps(tmp_path):
    app, client = setup(tmp_path)
    a = client.post('/api/register', json={'answers': {'name': 'A'}}).json()['ticket']
    b = client.post('/api/register', json={'answers': {'name': 'B'}}).json()['ticket']
    assert client.get('/api/ticket/' + a).json()['position'] == 1
    assert client.get('/api/ticket/' + b).json()['position'] == 2
    app.state.db.close()


def test_required_whitespace_is_rejected(tmp_path):
    app, client = setup(tmp_path)
    assert (
        client.post('/api/register', json={'answers': {'name': '   '}}).status_code
        == 422
    )
    app.state.db.close()


def test_field_structure_and_request_size_are_bounded(tmp_path):
    app, client = setup(tmp_path)
    client.delete('/api/session')
    field = {
        'id': 'x',
        'label': 'X',
        'type': 'dropdown',
        'required': True,
        'options': ['a'] * 10000,
    }
    assert (
        client.post(
            '/api/session',
            json={'name': 'Test', 'template': 'general', 'fields': [field]},
        ).status_code
        == 422
    )
    assert (
        client.post(
            '/api/session',
            content=b' ' * (6 * 1024 * 1024 + 1),
            headers={'content-type': 'application/json'},
        ).status_code
        == 413
    )
    app.state.db.close()
