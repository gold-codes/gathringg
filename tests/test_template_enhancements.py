from fastapi.testclient import TestClient
from gathringg.app import create_app
import json


def test_maximal_multibyte_form_and_body_limit(tmp_path):
    client = TestClient(create_app(tmp_path / 'limit.db', 'fictional passphrase'))
    client.headers['x-host-token'] = client.post('/api/host/login', json={'password': 'fictional passphrase'}).json()['token']
    fields = [{'id': str(i), 'label': '😀' * 120, 'description': '😀' * 500,
               'type': 'dropdown', 'required': True, 'options': ['😀' * 120] * 100} for i in range(40)]
    data = json.dumps({'name': '😀' * 120, 'template': 'general', 'fields': fields}).encode()
    response = client.post('/api/session', content=data, headers={'content-type': 'application/json'})
    assert response.status_code == 200
    assert response.json()['fields'] == fields
    response = client.post('/api/session', content=b' ' * (6 * 1024 * 1024 + 1))
    assert response.status_code == 413


def test_maximal_multibyte_answers_fit_but_oversize_is_rejected(tmp_path):
    client = TestClient(create_app(tmp_path / 'answers.db', 'fictional passphrase'))
    client.headers['x-host-token'] = client.post('/api/host/login', json={'password': 'fictional passphrase'}).json()['token']
    fields = [{'id': str(i), 'label': 'Notes', 'type': 'textarea', 'required': True} for i in range(40)]
    assert client.post('/api/session', json={'name': 'Example', 'template': 'general', 'fields': fields}).status_code == 200
    data = json.dumps({'answers': {str(i): '😀' * 2000 for i in range(40)}}).encode()
    assert client.post('/api/register', content=data, headers={'content-type': 'application/json'}).status_code == 200
    assert client.post('/api/register', content=b' ' * (1024 * 1024 + 1)).status_code == 413


def test_catalog_defaults_match_created_sessions(tmp_path):
    client = TestClient(create_app(tmp_path / 'test.db', 'fictional passphrase'))
    client.headers['x-host-token'] = client.post('/api/host/login', json={'password': 'fictional passphrase'}).json()['token']
    catalog = client.get('/api/templates').json()
    assert [t['id'] for t in catalog] == ['hospital', 'event', 'community', 'university', 'sports', 'general']
    for template in catalog:
        response = client.post('/api/session', json={'name': 'Example', 'template': template['id'], 'fields': template['fields']})
        assert response.status_code == 200
        assert response.json()['fields'] == template['fields']
        client.delete('/api/session')


def test_omitted_fields_preserve_legacy_single_name_field(tmp_path):
    client = TestClient(create_app(tmp_path / 'legacy.db', 'fictional passphrase'))
    client.headers['x-host-token'] = client.post('/api/host/login', json={'password': 'fictional passphrase'}).json()['token']
    for template, label in [('hospital', 'Patient name'), ('event', 'Name'), ('community', 'Name'), ('university', 'Name'), ('sports', 'Name'), ('general', 'Name')]:
        response = client.post('/api/session', json={'name': 'Example', 'template': template})
        assert response.json()['fields'] == [{'id': 'name', 'label': label, 'type': 'text', 'required': True}]
        client.delete('/api/session')


def test_long_text_and_description_round_trip_and_validation(tmp_path):
    client = TestClient(create_app(tmp_path / 'test.db', 'fictional passphrase'))
    client.headers['x-host-token'] = client.post('/api/host/login', json={'password': 'fictional passphrase'}).json()['token']
    field = {'id': 'notes', 'label': 'Notes', 'type': 'textarea', 'description': '<help>', 'required': True}
    payload = {'name': 'Example', 'template': 'general', 'fields': [field]}
    assert client.post('/api/session', json=payload).json()['fields'] == [field]
    assert client.post('/api/register', json={'answers': {'notes': 'first\nsecond'}}).status_code == 200
    assert client.get('/api/registrations').json()[0]['answers']['notes'] == 'first\nsecond'
    assert client.post('/api/register', json={'answers': {'notes': 'x' * 2001}}).status_code == 422
    client.delete('/api/session')
    field['description'] = 'x' * 501
    assert client.post('/api/session', json=payload).status_code == 422
