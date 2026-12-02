from fastapi.testclient import TestClient
from gathringg.app import create_app


def test_frontend_can_unassign_ticket(tmp_path):
    app = create_app(tmp_path / 'test.sqlite', 'pass')
    c = TestClient(app)
    h = {'x-host-token': c.post('/api/host/login', json={'password': 'pass'}).json()['token']}
    sid = c.post('/api/sessions', headers=h, json={'name': 'Test', 'template': 'general'}).json()['id']
    desk = c.post(f'/api/sessions/{sid}/desks', headers=h, json={'name': 'Help'}).json()['id']
    ticket = c.post(f'/api/sessions/{sid}/register', json={'answers': {'name': 'Test'}}).json()['ticket']
    url = f'/api/sessions/{sid}/registrations/{ticket}/assignment'
    assert c.post(url, headers=h, json={'desk_id': desk, 'priority': 3}).status_code == 200
    response = c.post(url, headers=h, json={'desk_id': None, 'priority': 0})
    assert response.status_code == 200
    assert c.get(f'/api/sessions/{sid}/registrations', headers=h).json()[0]['desk_id'] is None
    assert c.get('/api/ticket/' + ticket).json()['position'] == 1
