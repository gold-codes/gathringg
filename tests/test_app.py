from fastapi.testclient import TestClient
from gathringg.app import create_app


def test_session_registration_flow(tmp_path):
    client = TestClient(
        create_app(tmp_path / 'data.sqlite', 'fictional test passphrase')
    )
    client.headers['x-host-token'] = client.post(
        '/api/host/login', json={'password': 'fictional test passphrase'}
    ).json()['token']
    templates = client.get('/api/templates').json()
    assert len(templates) == 6
    session = client.post(
        '/api/session',
        json={
            'name': 'Fictional event',
            'template': 'event',
            'database_hours': 24,
            'record_hours': 72,
        },
    ).json()
    assert session['accepting'] is True
    fields = session['fields']
    payload = {
        f['id']: ('Example' if f['type'] == 'text' else f.get('options', [''])[0])
        for f in fields
        if f['required']
    }
    response = client.post('/api/register', json={'answers': payload})
    assert response.status_code == 200
    ticket = response.json()['ticket']
    assert client.get('/api/ticket/' + ticket).json()['status'] == 'waiting'
    assert client.get('/api/registrations').json()[0]['answers'] == payload
