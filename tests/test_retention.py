from fastapi.testclient import TestClient
from gathringg.app import create_app


def test_retention_and_access(tmp_path):
    now = [100000.0]
    path = tmp_path / 'data.sqlite'
    app = create_app(path, 'fictional passphrase', clock=lambda: now[0])
    client = TestClient(app)
    assert client.get('/api/registrations').status_code == 403
    client.headers['x-host-token'] = client.post(
        '/api/host/login', json={'password': 'fictional passphrase'}
    ).json()['token']
    s = client.post(
        '/api/session',
        json={
            'name': 'Example',
            'template': 'general',
            'database_hours': 48,
            'record_hours': 24,
        },
    )
    assert s.status_code == 200
    assert client.post('/api/register', json={'answers': {}}).status_code == 422
    one = client.post(
        '/api/register', json={'answers': {'name': 'Fictional Alice'}}
    ).json()['ticket']
    two = client.post(
        '/api/register', json={'answers': {'name': 'Fictional Bob'}}
    ).json()['ticket']
    assert one != two
    assert b'Fictional Alice' not in path.read_bytes()
    assert (
        client.post(
            '/api/registrations/' + one + '/status', json={'status': 'completed'}
        ).status_code
        == 200
    )
    assert client.get('/api/ticket/' + two).json()['position'] == 1
    now[0] += 86401
    assert client.get('/api/ticket/' + one).status_code == 404
    assert client.get('/api/session').json() is not None
    now[0] += 86400
    assert client.get('/api/session').json() is None


def test_database_expiry_during_restart(tmp_path):
    now = [100000.0]
    path = tmp_path / 'restart.sqlite'
    app = create_app(path, 'fictional passphrase', clock=lambda: now[0])
    client = TestClient(app)
    client.headers['x-host-token'] = client.post(
        '/api/host/login', json={'password': 'fictional passphrase'}
    ).json()['token']
    client.post(
        '/api/session',
        json={
            'name': 'Example',
            'template': 'event',
            'database_hours': 24,
            'record_hours': 72,
        },
    )
    ticket = client.post('/api/register', json={'answers': {'name': 'Example'}}).json()[
        'ticket'
    ]
    app.state.db.close()
    now[0] += 86401
    restarted = create_app(path, 'fictional passphrase', clock=lambda: now[0])
    assert (
        restarted.state.db.execute('SELECT count(*) FROM registrations').fetchone()[0]
        == 0
    )
    assert TestClient(restarted).get('/api/ticket/' + ticket).status_code == 404
