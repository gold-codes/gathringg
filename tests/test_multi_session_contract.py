import sqlite3
from functools import wraps

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from gathringg.multi_session import install


class SessionInput(BaseModel):
    name: str
    template: str = 'general'
    database_hours: int = 1
    record_hours: int = 1
    fields: list | None = None


class Answers(BaseModel):
    answers: dict


class Accepting(BaseModel):
    accepting: bool


class Status(BaseModel):
    status: str


class Cipher:
    def encrypt(self, value):
        return value

    def decrypt(self, value):
        return value


@pytest.fixture
def api():
    db = sqlite3.connect(':memory:', check_same_thread=False)
    db.executescript('CREATE TABLE sessions_v2 (id TEXT PRIMARY KEY, expires REAL, payload BLOB); CREATE TABLE tickets_v2 (seq INTEGER PRIMARY KEY, session_id TEXT, ticket TEXT, created REAL, expires REAL, status TEXT, payload BLOB);')
    time = [1000]
    calls = []
    def clock():
        calls.append(db.in_transaction)
        return time[0]
    def synchronized(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except BaseException:
                db.rollback()
                raise
        return wrapper
    def host(token):
        if token != 'host':
            raise HTTPException(403)
    def validate_answers(fields, answers):
        if set(answers) != set(fields):
            raise HTTPException(422)
    app = FastAPI()
    install(app, db, Cipher(), clock, synchronized, host, SessionInput, Answers, Accepting, Status, {'general': {}}, lambda _: ['name'], lambda fields: None, validate_answers, [1], [1])
    yield TestClient(app), db, time, calls
    db.close()


def create(client, name, fields=None):
    result = client.post('/api/sessions', headers={'x-host-token': 'host'}, json={'name': name, 'fields': fields})
    assert result.status_code == 200
    return result.json()


def test_present_null_precondition_is_stale(api):
    client, db, _, _ = api
    session = create(client, 'One')
    result = client.post(f"/api/sessions/{session['id']}/register", json={'answers': {'name': 'Alice', '__gathringg_session_precondition__': None}})
    assert result.status_code == 409
    assert db.execute('SELECT count(*) FROM tickets_v2').fetchone()[0] == 0


def test_registration_uses_one_transactional_clock_snapshot(api):
    client, _, _, calls = api
    session = create(client, 'One')
    calls.clear()
    result = client.post(f"/api/sessions/{session['id']}/register", json={'answers': {'name': 'Alice'}})
    assert result.status_code == 200
    assert calls == [True]


def test_status_uses_one_transactional_snapshot(api):
    client, _, _, calls = api
    session = create(client, 'One')
    sid = session['id']
    ticket = client.post(f'/api/sessions/{sid}/register', json={'answers': {'name': 'A'}}).json()['ticket']
    calls.clear()
    result = client.post(f'/api/sessions/{sid}/registrations/{ticket}/status', headers={'x-host-token': 'host'}, json={'status': 'called'})
    assert result.status_code == 200
    assert calls == [True]


def test_queue_read_uses_one_transactional_snapshot(api):
    client, _, _, calls = api
    sid = create(client, 'One')['id']
    calls.clear()
    assert client.get(f'/api/sessions/{sid}/registrations', headers={'x-host-token': 'host'}).status_code == 200
    assert calls == [True]


def test_two_sessions_lifecycle_and_isolation(api):
    client, db, _, _ = api
    h = {'x-host-token': 'host'}
    a = create(client, 'One', ['name'])
    b = create(client, 'Two', ['email'])
    pa, pb = f"/api/sessions/{a['id']}", f"/api/sessions/{b['id']}"
    assert client.post(pb + '/register', json={'answers': {'name': 'A'}}).status_code == 422
    marker = {'name': a['name'], 'created': a['created'], 'id': a['id']}
    assert client.post(pb + '/register', json={'answers': {'email': 'B', '__gathringg_session_precondition__': marker}}).status_code == 409
    ta = client.post(pa + '/register', json={'answers': {'name': 'A', '__gathringg_session_precondition__': marker}}).json()['ticket']
    tb = client.post(pb + '/register', json={'answers': {'email': 'B'}}).json()['ticket']
    assert client.post(pb + f'/registrations/{ta}/status', headers=h, json={'status': 'called'}).status_code == 404
    assert client.post(pa + f'/registrations/{ta}/status', headers=h, json={'status': 'called'}).status_code == 200
    assert client.get(pa + '/registrations', headers=h).json()[0]['status'] == 'called'
    assert client.get(pb + '/registrations', headers=h).json()[0]['status'] == 'waiting'
    assert client.post(pa + '/accepting', headers=h, json={'accepting': False}).status_code == 200
    assert client.post(pa + '/register', json={'answers': {'name': 'C'}}).status_code == 409
    assert client.post(pa + '/accepting', headers=h, json={'accepting': True}).status_code == 200
    assert client.post(pa + '/register', json={'answers': {'name': 'C'}}).status_code == 200
    assert client.delete(pa, headers=h).status_code == 200
    assert client.get(pa).status_code == 404
    assert client.get(pb + '/registrations', headers=h).json()[0]['ticket'] == tb
    assert db.execute('SELECT count(*) FROM tickets_v2 WHERE session_id=?', (a['id'],)).fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM tickets_v2 WHERE session_id=?', (b['id'],)).fetchone()[0] == 1


def test_exact_session_and_ticket_expiry(api):
    client, db, time, _ = api
    h = {'x-host-token': 'host'}
    a = create(client, 'One')
    time[0] += 10
    b = create(client, 'Two')
    pb = f"/api/sessions/{b['id']}"
    ticket = client.post(pb + '/register', json={'answers': {'name': 'B'}}).json()['ticket']
    db.execute('UPDATE tickets_v2 SET expires=? WHERE ticket=?', (b['expires'] - 1, ticket))
    db.commit()
    time[0] = b['expires'] - 2
    assert len(client.get(pb + '/registrations', headers=h).json()) == 1
    time[0] = b['expires'] - 1
    assert client.get(pb + '/registrations', headers=h).json() == []
    assert client.post(pb + f'/registrations/{ticket}/status', headers=h, json={'status': 'called'}).status_code == 404
    assert client.get(f"/api/sessions/{a['id']}").status_code == 404
    assert client.get(pb).status_code == 200
    time[0] = b['expires']
    assert client.get(pb).status_code == 404
    assert client.post(pb + '/register', json={'answers': {'name': 'late'}}).status_code == 404
    assert client.get(pb + '/registrations', headers=h).status_code == 404
