import pytest
from fastapi.testclient import TestClient
from gathringg.app import create_app


def test_wrong_passphrase_and_origin_rejected(tmp_path):
    path = tmp_path / 'test.sqlite'
    app = create_app(path, 'fictional password')
    client = TestClient(app)
    assert (
        client.post(
            '/api/session', headers={'Origin': 'http://evil.example'}, json={}
        ).status_code
        == 403
    )
    app.state.db.close()
    with pytest.raises(ValueError, match='Incorrect passphrase'):
        create_app(path, 'wrong password')


def test_offline_assets_are_local(tmp_path):
    client = TestClient(create_app(tmp_path / 'test.sqlite', 'fictional password'))
    html = client.get('/').text
    assert '/static/style.css' in html and '/static/app.js' in html
    for asset in ('/static/style.css', '/static/app.js'):
        response = client.get(asset)
        assert response.status_code == 200
        assert 'https://' not in response.text


def test_registration_closed_and_fields_validated(tmp_path):
    app = create_app(tmp_path / 'test.sqlite', 'fictional password')
    client = TestClient(app)
    client.headers['x-host-token'] = client.post(
        '/api/host/login', json={'password': 'fictional password'}
    ).json()['token']
    f = [
        {
            'id': 'choice',
            'label': 'Choice',
            'type': 'radio',
            'required': True,
            'options': ['A', 'B'],
        }
    ]
    assert (
        client.post(
            '/api/session', json={'name': 'Test', 'template': 'general', 'fields': f}
        ).status_code
        == 200
    )
    assert (
        client.post('/api/register', json={'answers': {'choice': 'C'}}).status_code
        == 422
    )
    assert (
        client.post('/api/register', json={'answers': {'choice': 'A'}}).status_code
        == 200
    )
    client.post('/api/session/accepting', json={'accepting': False})
    assert (
        client.post('/api/register', json={'answers': {'choice': 'A'}}).status_code
        == 409
    )
