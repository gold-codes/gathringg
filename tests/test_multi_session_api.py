from fastapi.testclient import TestClient
from gathringg.app import create_app


def test_scoped_sessions_isolate_registration_and_host_queue(tmp_path):
    client = TestClient(create_app(tmp_path / 'test.sqlite', 'test password'))
    token = client.post('/api/host/login', json={'password': 'test password'}).json()['token']
    headers = {'x-host-token': token}
    assert client.get('/api/sessions').status_code == 403
    data = {'name': 'One', 'template': 'general'}
    a = client.post('/api/sessions', json=data, headers=headers).json()
    data['name'] = 'Two'
    b = client.post('/api/sessions', json=data, headers=headers).json()
    assert a['id'] != b['id']
    assert len(client.get('/api/sessions', headers=headers).json()) == 2
    visitor = TestClient(client.app.state.visitor_app)
    assert visitor.get('/api/sessions/' + a['id']).json()['name'] == 'One'
    ticket = visitor.post('/api/sessions/' + a['id'] + '/register', json={'answers': {'name': 'Alice'}}).json()['ticket']
    assert len(client.get('/api/sessions/' + a['id'] + '/registrations', headers=headers).json()) == 1
    assert client.get('/api/sessions/' + b['id'] + '/registrations', headers=headers).json() == []
    assert visitor.get('/api/ticket/' + ticket).json()['position'] == 1
    assert client.delete('/api/sessions/' + a['id'], headers=headers).status_code == 200
    assert visitor.get('/api/ticket/' + ticket).status_code == 404
    assert visitor.get('/api/sessions/' + b['id']).status_code == 200
