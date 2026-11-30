"""Expiry between the middleware's snapshot and a protected operation."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock

from fastapi.testclient import TestClient
import pytest

from gathringg.app import create_app


class BoundaryClock:
    def __init__(self):
        self.now = 1000.0
        self.armed = False
        self.lock = Lock()
        self.snapshot_taken = Event()
        self.resume = Event()

    def __call__(self):
        with self.lock:
            snapshot = self.now
            pause = self.armed
            self.armed = False
        if pause:
            self.snapshot_taken.set()
            if not self.resume.wait(5):
                raise TimeoutError('test did not release middleware clock')
        return snapshot

    def advance_at_next_snapshot(self, deadline):
        with self.lock:
            self.now = deadline - 1
            self.armed = True

    def advance(self, deadline):
        with self.lock:
            self.now = deadline
        self.resume.set()


@pytest.mark.parametrize('expiry', ['record', 'session'])
@pytest.mark.parametrize('operation', ['ticket', 'qr', 'registrations', 'update'])
def test_expiry_between_middleware_and_handler(tmp_path, expiry, operation):
    clock = BoundaryClock()
    app = create_app(tmp_path / 'isolated.sqlite', 'test password', clock=clock)
    client = TestClient(app)
    try:
        login = client.post('/api/host/login', json={'password': 'test password'})
        assert login.status_code == 200
        client.headers['x-host-token'] = login.json()['token']
        session = client.post('/api/session', json={
            'name': 'Event', 'template': 'general',
            'database_hours': 48 if expiry == 'record' else 24,
            'record_hours': 24 if expiry == 'record' else 72,
        })
        assert session.status_code == 200
        registered = client.post('/api/register', json={'answers': {'name': 'Alice'}})
        assert registered.status_code == 200
        ticket = registered.json()['ticket']
        record_deadline = app.state.db.execute(
            'SELECT expires FROM registrations WHERE ticket=?', (ticket,)
        ).fetchone()[0]
        deadline = record_deadline if expiry == 'record' else session.json()['expires']
        assert (record_deadline < session.json()['expires']) == (expiry == 'record')
        clock.advance_at_next_snapshot(deadline)

        def request():
            if operation == 'ticket':
                return client.get('/api/ticket/' + ticket)
            if operation == 'qr':
                return client.get('/api/ticket/' + ticket + '/qr')
            if operation == 'registrations':
                return client.get('/api/registrations')
            return client.post('/api/registrations/' + ticket + '/status', json={'status': 'called'})

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(request)
            try:
                assert clock.snapshot_taken.wait(5), 'middleware did not read the clock'
                clock.advance(deadline)
                response = future.result(timeout=5)
            finally:
                clock.resume.set()

        if operation == 'registrations':
            assert response.status_code == 200
            assert response.json() == []
        else:
            assert response.status_code == 404
        assert app.state.db.execute('SELECT count(*) FROM registrations').fetchone()[0] == 0
        if expiry == 'session':
            assert app.state.db.execute("SELECT count(*) FROM meta WHERE key='session'").fetchone()[0] == 0
    finally:
        clock.resume.set()
        client.close()
        app.state.db.close()
