from fastapi.testclient import TestClient
from gathringg.app import create_app
import importlib.util
from pathlib import Path
import sys
from unittest.mock import patch


def test_probe_replacement_after_last_get_cannot_register(tmp_path):
    spec = importlib.util.spec_from_file_location('probe', Path(__file__).resolve().parents[1] / 'tools' / 'pi_visitor_test.py')
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    app = create_app(tmp_path / 'probe.db', 'password', clock=lambda: 123.0)
    host, visitor = TestClient(app), TestClient(app.state.visitor_app)
    token = host.post('/api/host/login', json={'password': 'password'}).json()['token']
    headers = {'x-host-token': token}
    payload = {'name': 'fictional test', 'template': 'event'}
    host.post('/api/session', json=payload, headers=headers)
    gets = 0

    def request(_opener, url, data=None):
        nonlocal gets
        if url.endswith('/api/session'):
            result = visitor.get('/api/session').json()
            gets += 1
            if gets == 2:
                host.delete('/api/session', headers=headers)
                host.post('/api/session', json=payload, headers=headers)
            return result
        response = visitor.post('/api/register', json=data)
        assert response.status_code == 409
        raise ValueError('registration rejected')

    argv = ['probe', 'https://example.invalid', '--start-at', '150',
            '--session-name', 'fictional test', '--session-created', '123']
    with patch.object(sys, 'argv', argv), patch.object(probe.time, 'time', return_value=100), \
         patch.object(probe.time, 'sleep'), patch.object(probe, 'request', side_effect=request):
        assert probe.main() == 1
    assert gets == 2
    assert host.get('/api/registrations', headers=headers).json() == []


def test_precondition_rejects_replaced_session_and_keeps_normal_registration(tmp_path):
    app = create_app(tmp_path / 'atomic.db', 'password', clock=lambda: 123.0)
    host, visitor = TestClient(app), TestClient(app.state.visitor_app)
    token = host.post('/api/host/login', json={'password': 'password'}).json()['token']
    headers = {'x-host-token': token}
    payload = {'name': 'fictional test', 'template': 'event'}
    first = host.post('/api/session', json=payload, headers=headers).json()
    assert visitor.get('/api/session').json() == first
    assert host.delete('/api/session', headers=headers).status_code == 200
    second = host.post('/api/session', json=payload, headers=headers).json()
    conditional = {'name': 'Fictional Visitor', '__gathringg_session_precondition__': {
        'name': first['name'], 'created': first['created'], 'id': first['id']}}
    assert visitor.post('/api/register', json={'answers': conditional}).status_code == 409
    assert host.get('/api/registrations', headers=headers).json() == []
    conditional['__gathringg_session_precondition__']['id'] = second['id']
    assert visitor.post('/api/register', json={'answers': conditional}).status_code == 200
    assert visitor.post('/api/register', json={'answers': {'name': 'Normal'}}).status_code == 200
    assert host.post('/api/register', json={'answers': {'name': 'Normal'}}).status_code == 200
