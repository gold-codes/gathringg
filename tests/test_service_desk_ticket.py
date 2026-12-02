import base64
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi.testclient import TestClient
from gathringg.app import create_app


def setup_desk(tmp_path):
    app = create_app(tmp_path / 'synthetic.sqlite', 'test password')
    client = TestClient(app)
    headers = {'x-host-token': client.post('/api/host/login', json={'password': 'test password'}).json()['token']}
    session = client.post('/api/sessions', json={'name': 'Synthetic', 'template': 'general'}, headers=headers).json()['id']
    db = app.state.db
    salt = db.execute("SELECT value FROM meta WHERE key='salt'").fetchone()[0]
    cipher = Fernet(base64.urlsafe_b64encode(Scrypt(salt=salt, length=32, n=2**14, r=8, p=1).derive(b'test password')))
    db.execute('INSERT INTO desks_v3 VALUES (?,?,?,?)', (session, 'desk', cipher.encrypt(b'Help'), 1))
    db.commit()
    return app, client, headers, session


def test_assigned_visitor_position_and_host_details(tmp_path):
    app, client, headers, session = setup_desk(tmp_path)
    tickets = []
    for priority in (0, 5):
        ticket = client.post(f'/api/sessions/{session}/register', json={'answers': {'name': 'Fictional'}}).json()['ticket']
        app.state.db.execute('INSERT INTO assignments_v3 VALUES (?,?,?,?)', (ticket, session, 'desk', priority))
        app.state.db.commit()
        tickets.append(ticket)
    assert client.get('/api/ticket/' + tickets[0]).json() == {'status': 'waiting', 'position': 2, 'desk_name': 'Help'}
    entries = client.get(f'/api/sessions/{session}/registrations', headers=headers).json()
    assert (entries[1]['desk_id'], entries[1]['priority'], entries[1]['desk_name']) == ('desk', 5, 'Help')


def test_assigned_transitions_and_busy_desk(tmp_path):
    app, client, headers, session = setup_desk(tmp_path)
    tickets = []
    for _ in range(2):
        ticket = client.post(f'/api/sessions/{session}/register', json={'answers': {'name': 'Fictional'}}).json()['ticket']
        app.state.db.execute('INSERT INTO assignments_v3 VALUES (?,?,?,?)', (ticket, session, 'desk', 0))
        app.state.db.commit()
        tickets.append(ticket)
    def change(ticket, status):
        return client.post(f'/api/sessions/{session}/registrations/{ticket}/status', headers=headers, json={'status': status})
    assert change(tickets[0], 'completed').status_code == 409
    assert change(tickets[0], 'called').status_code == 200
    assert change(tickets[1], 'called').status_code == 409
    assert change(tickets[0], 'in_service').status_code == 200
    assert change(tickets[1], 'called').status_code == 409
    assert change(tickets[0], 'completed').status_code == 200
    assert change(tickets[1], 'called').status_code == 200


def test_expiry_and_delete_remove_only_related_data(tmp_path):
    app, client, headers, session = setup_desk(tmp_path)
    db = app.state.db
    other = client.post('/api/sessions', json={'name': 'Other', 'template': 'general'}, headers=headers).json()['id']
    encrypted = db.execute('SELECT name FROM desks_v3 WHERE session_id=?', (session,)).fetchone()[0]
    db.execute('INSERT INTO desks_v3 VALUES (?,?,?,?)', (other, 'desk', encrypted, 1))
    tickets = []
    for sid in (session, other):
        ticket = client.post(f'/api/sessions/{sid}/register', json={'answers': {'name': 'Fictional'}}).json()['ticket']
        db.execute('INSERT INTO assignments_v3 VALUES (?,?,?,?)', (ticket, sid, 'desk', 0))
        db.commit()
        tickets.append(ticket)
    assert client.post(f'/api/sessions/{other}/registrations/{tickets[0]}/status', headers=headers, json={'status': 'called'}).status_code == 404
    db.execute('UPDATE tickets_v2 SET expires=0 WHERE ticket=?', (tickets[0],))
    db.commit()
    assert client.get('/api/ticket/' + tickets[0]).status_code == 404
    assert db.execute('SELECT ticket FROM assignments_v3').fetchall() == [(tickets[1],)]
    assert client.delete(f'/api/sessions/{other}', headers=headers).status_code == 200
    assert db.execute('SELECT count(*) FROM assignments_v3').fetchone()[0] == 0
    assert db.execute('SELECT session_id FROM desks_v3').fetchall() == [(session,)]
    db.execute('UPDATE sessions_v2 SET expires=0 WHERE id=?', (session,))
    db.commit()
    client.get('/api/ticket/not-a-ticket')
    assert db.execute('SELECT count(*) FROM desks_v3').fetchone()[0] == 0


def test_v2_scoped_paths_remain_usable(tmp_path):
    path = tmp_path / 'v2.sqlite'
    app = create_app(path, 'test password')
    db = app.state.db
    db.execute('DROP TABLE assignments_v3')
    db.execute('DROP TABLE desks_v3')
    db.execute('UPDATE gathringg_schema SET version=2')
    db.commit()
    db.close()
    app = create_app(path, 'test password')
    client = TestClient(app)
    headers = {'x-host-token': client.post('/api/host/login', json={'password': 'test password'}).json()['token']}
    session = client.post('/api/sessions', json={'name': 'V2', 'template': 'general'}, headers=headers).json()['id']
    ticket = client.post(f'/api/sessions/{session}/register', json={'answers': {'name': 'Fictional'}}).json()['ticket']
    assert client.get('/api/ticket/' + ticket).json() == {'status': 'waiting', 'position': 1}
    url = f'/api/sessions/{session}/registrations/{ticket}/status'
    assert client.post(url, headers=headers, json={'status': 'completed'}).status_code == 200
    assert client.post(url, headers=headers, json={'status': 'waiting'}).status_code == 200
    assert client.delete(f'/api/sessions/{session}', headers=headers).status_code == 200
