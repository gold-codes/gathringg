import pytest
from fastapi.testclient import TestClient
from gathringg.app import create_app


def test_configured_ticket_qr_origin_is_explicit(tmp_path, monkeypatch):
    captured = []
    import gathringg.app as module

    real_make = module.qrcode.make
    monkeypatch.setattr(
        module.qrcode,
        'make',
        lambda value: (captured.append(value), real_make(value))[1],
    )
    app = create_app(
        tmp_path / 'db', 'password', ticket_origin='http://192.168.1.25:8000'
    )
    client = TestClient(app)
    token = client.post('/api/host/login', json={'password': 'password'}).json()[
        'token'
    ]
    client.post(
        '/api/session',
        json={'name': 'Event', 'template': 'event'},
        headers={'x-host-token': token},
    )
    ticket = client.post('/api/register', json={'answers': {'name': 'Example'}}).json()[
        'ticket'
    ]
    assert client.get('/api/ticket/' + ticket + '/qr').status_code == 200
    assert captured == ['http://192.168.1.25:8000/?ticket=' + ticket]
    assert (
        client.get('/api/session', headers={'host': '192.168.1.25:8000'}).status_code
        == 403
    )


@pytest.mark.parametrize(
    'origin',
    [
        'https://evil.example',
        'http://127.0.0.1:8000',
        'http://192.168.1.2:99999',
        'http://192.168.1.2/path',
        'http://user@192.168.1.2',
        'http://192.168.1.2?x=1',
        'http://192.168.1.2#x',
        'http://192.168.1.2\\@evil.example',
        'http://192.168.1.2:',
    ],
)
def test_rejects_unsafe_ticket_origins(tmp_path, origin):
    with pytest.raises(ValueError):
        create_app(tmp_path / 'db', 'password', ticket_origin=origin)


def test_default_qr_and_rebinding_guard(tmp_path, monkeypatch):
    captured = []
    import gathringg.app as module

    real_make = module.qrcode.make
    monkeypatch.setattr(
        module.qrcode,
        'make',
        lambda value: (captured.append(value), real_make(value))[1],
    )
    client = TestClient(
        create_app(tmp_path / 'db', 'password'), base_url='http://localhost:8000'
    )
    token = client.post('/api/host/login', json={'password': 'password'}).json()[
        'token'
    ]
    client.post(
        '/api/session',
        json={'name': 'Event', 'template': 'event'},
        headers={'x-host-token': token},
    )
    ticket = client.post('/api/register', json={'answers': {'name': 'Example'}}).json()[
        'ticket'
    ]
    assert client.get('/api/ticket/' + ticket + '/qr').status_code == 200
    assert captured == ['http://localhost:8000/?ticket=' + ticket]
    for host in (
        'evil.example',
        'localhost:evil.example',
        'localhost:8000:evil',
        '127.0.0.1:99999',
        'localhost:',
    ):
        assert client.get('/api/session', headers={'host': host}).status_code == 403
    assert (
        client.get(
            '/api/session', headers={'origin': 'http://evil.example'}
        ).status_code
        == 403
    )
