from fastapi.testclient import TestClient
from gathringg.app import create_app


def test_host_requires_password_and_visitor_cannot_retrieve_credentials(tmp_path):
    app = create_app(tmp_path / 'db.sqlite', 'fictional password')
    client = TestClient(app)
    assert client.get('/api/host-token').status_code == 404
    assert client.get('/api/registrations').status_code == 403
    assert client.post('/api/host/login', json={'password': 'wrong'}).status_code == 403
    login = client.post('/api/host/login', json={'password': 'fictional password'})
    assert login.status_code == 200
    assert (
        client.get(
            '/api/registrations', headers={'x-host-token': login.json()['token']}
        ).status_code
        == 200
    )
    assert (
        client.post(
            '/api/host/login',
            headers={'Origin': 'http://evil.example'},
            json={'password': 'fictional password'},
        ).status_code
        == 403
    )
    app.state.db.close()


def test_ui_supports_login_and_automatic_updates(tmp_path):
    client = TestClient(create_app(tmp_path / 'db.sqlite', 'fictional password'))
    js = client.get('/static/app.js').text
    assert '/api/host/login' in js
    assert 'setInterval' in js
    assert '/api/host-token' not in js
    client.app.state.db.close()


def test_app_creation_avoids_deprecated_lifecycle_hooks(tmp_path):
    import warnings

    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter('always')
        app = create_app(tmp_path / 'db.sqlite', 'fictional password')
    assert not [w for w in captured if issubclass(w.category, DeprecationWarning)]
    app.state.db.close()
