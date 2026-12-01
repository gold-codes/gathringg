import json

import pytest
from fastapi.testclient import TestClient
from gathringg.app import create_app


@pytest.mark.parametrize('missing', ['salt', 'check'])
def test_existing_v2_missing_key_metadata_fails_without_writes(tmp_path, missing):
    path = tmp_path / 'synthetic.sqlite'
    app = create_app(path, 'test password')
    app.state.db.execute('DELETE FROM meta WHERE key=?', (missing,))
    app.state.db.commit()
    app.state.db.close()
    before = path.read_bytes()
    with pytest.raises((RuntimeError, ValueError)):
        create_app(path, 'test password')
    assert path.read_bytes() == before


def test_scoped_session_rejects_unauthorized_before_body_limit(tmp_path):
    client = TestClient(create_app(tmp_path / 'synthetic.sqlite', 'test password'))
    response = client.post('/api/sessions', content=b'x' * (7 * 1024 * 1024))
    assert response.status_code == 403


def test_maximum_scoped_form_and_visitor_answers(tmp_path):
    app = create_app(tmp_path / 'synthetic.sqlite', 'test password')
    host = TestClient(app)
    token = host.post('/api/host/login', json={'password': 'test password'}).json()['token']
    fields = [{'id': f'f{i}', 'label': '😀' * 120, 'description': '😀' * 500,
               'type': 'dropdown', 'required': True, 'options': ['😀' * 120] * 100}
              for i in range(40)]
    body = json.dumps({'name': 'Example', 'template': 'general', 'fields': fields}).encode()
    assert len(body) > 131072
    response = host.post('/api/sessions', content=body, headers={'x-host-token': token, 'content-type': 'application/json'})
    assert response.status_code == 200, response.text
    visitor = TestClient(app.state.visitor_app)
    sid = response.json()['id']
    assert visitor.post('/api/sessions', content=body).status_code == 404
    assert visitor.post(f'/api/sessions/{sid}/register', json={'answers': {f'f{i}': '😀' * 120 for i in range(40)}}).status_code == 200


def test_maximum_scoped_visitor_text_answers(tmp_path):
    app = create_app(tmp_path / 'synthetic.sqlite', 'test password')
    host = TestClient(app)
    token = host.post('/api/host/login', json={'password': 'test password'}).json()['token']
    fields = [{'id': f'f{i}', 'label': 'Name', 'type': 'text', 'required': True} for i in range(40)]
    sid = host.post('/api/sessions', json={'name': 'Example', 'template': 'general', 'fields': fields}, headers={'x-host-token': token}).json()['id']
    body = json.dumps({'answers': {f'f{i}': '😀' * 2000 for i in range(40)}}).encode()
    assert len(body) > 131072
    visitor = TestClient(app.state.visitor_app)
    response = visitor.post(f'/api/sessions/{sid}/register', content=body, headers={'content-type': 'application/json'})
    assert response.status_code == 200, response.text
    assert visitor.post(f'/api/sessions/{sid}/register', content=b'x' * (1024 * 1024 + 1)).status_code == 413
    assert host.post('/api/sessions/invalid/register', content=b'x' * (131072 + 1)).status_code == 413
    assert host.post('/api/sessions', content=b'x' * (6 * 1024 * 1024 + 1), headers={'x-host-token': token}).status_code == 413
