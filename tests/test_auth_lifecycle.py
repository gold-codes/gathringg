from fastapi.testclient import TestClient
from gathringg.app import create_app
import gathringg.app as module


def test_token_expiry_and_logout(tmp_path, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: now[0])
    app = create_app(tmp_path / 'db', 'x')
    client = TestClient(app)
    token = client.post('/api/host/login', json={'password': 'x'}).json()['token']
    headers = {'x-host-token': token}
    assert client.post('/api/host/logout', headers=headers).status_code == 200
    assert client.get('/api/registrations', headers=headers).status_code == 403
    token = client.post('/api/host/login', json={'password': 'x'}).json()['token']
    now[0] += 8 * 3600
    assert (
        client.get('/api/registrations', headers={'x-host-token': token}).status_code
        == 403
    )
    app.state.db.close()


def test_login_rate_limited_before_scrypt_and_recovers(tmp_path, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: now[0])
    app = create_app(tmp_path / 'db', 'x')
    client = TestClient(app)
    for _ in range(5):
        assert (
            client.post('/api/host/login', json={'password': 'bad'}).status_code == 403
        )
    original = module.Scrypt

    def forbidden(*args, **kwargs):
        raise AssertionError('rate limited request must not run scrypt')

    monkeypatch.setattr(module, 'Scrypt', forbidden)
    assert client.post('/api/host/login', json={'password': 'x'}).status_code == 429
    monkeypatch.setattr(module, 'Scrypt', original)
    now[0] += 61
    assert client.post('/api/host/login', json={'password': 'x'}).status_code == 200
    app.state.db.close()


def test_ui_has_logout_and_clears_host_view(tmp_path):
    client = TestClient(create_app(tmp_path / "db", "x"))
    js = client.get("/static/app.js").text
    assert "/api/host/logout" in js
    normalized_js = js.replace('"', "'")
    assert "hostContent').innerHTML = ''" in normalized_js
    assert "notice').textContent = ''" in normalized_js
    client.app.state.db.close()


def test_existing_long_passphrase_remains_usable(tmp_path):
    password = "x" * 1025
    path = tmp_path / "db"
    app = create_app(path, password)
    app.state.db.close()
    app = create_app(path, password)
    assert (
        TestClient(app).post("/api/host/login", json={"password": password}).status_code
        == 200
    )
    app.state.db.close()
