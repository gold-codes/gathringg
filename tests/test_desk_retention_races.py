import concurrent.futures
import threading

import pytest
from fastapi.testclient import TestClient

from gathringg.app import create_app


@pytest.fixture
def desk_env(tmp_path):
    now = [1000.0]
    app = create_app(tmp_path / 'disposable.sqlite', 'synthetic-pass', clock=lambda: now[0])
    client = TestClient(app)
    headers = {'x-host-token': client.post('/api/host/login', json={'password': 'synthetic-pass'}).json()['token']}
    yield client, headers, app.state.db, now
    client.close()
    app.state.db.close()


def setup_session(c, h, database_hours, record_hours):
    response = c.post('/api/sessions', headers=h, json={'name': 'Synthetic', 'template': 'general', 'database_hours': database_hours, 'record_hours': record_hours})
    assert response.status_code == 200
    sid = response.json()['id']
    desk = c.post(f'/api/sessions/{sid}/desks', headers=h, json={'name': 'Desk'}).json()['id']
    ticket = c.post(f'/api/sessions/{sid}/register', json={'answers': {'name': 'Visitor'}}).json()['ticket']
    response = c.post(f'/api/sessions/{sid}/registrations/{ticket}/assignment', headers=h, json={'desk_id': desk, 'priority': 1})
    assert response.status_code == 200
    return sid, desk, ticket


def test_independent_deadlines_physically_purge_only_expired_rows(desk_env):
    c, h, db, now = desk_env
    short_record = setup_session(c, h, 72, 24)
    short_session = setup_session(c, h, 24, 72)
    live = setup_session(c, h, 72, 72)
    now[0] += 24 * 3600
    # The ticket endpoint invokes the real application purge at the exact boundary.
    assert c.get('/api/ticket/' + live[2]).status_code == 200
    assert set(db.execute('SELECT id FROM sessions_v2').fetchall()) == {(short_record[0],), (live[0],)}
    assert set(db.execute('SELECT ticket FROM tickets_v2').fetchall()) == {(live[2],)}
    assert set(db.execute('SELECT session_id,id FROM desks_v3').fetchall()) == {(short_record[0], short_record[1]), (live[0], live[1])}
    assert db.execute('SELECT ticket FROM assignments_v3').fetchall() == [(live[2],)]


def test_simultaneous_transfers_have_one_final_assignment(desk_env):
    c, h, db, _ = desk_env
    sid, first, ticket = setup_session(c, h, 72, 72)
    second = c.post(f'/api/sessions/{sid}/desks', headers=h, json={'name': 'Second'}).json()['id']
    third = c.post(f'/api/sessions/{sid}/desks', headers=h, json={'name': 'Third'}).json()['id']
    barrier = threading.Barrier(2)
    def transfer(desk):
        barrier.wait(timeout=5)
        return c.post(f'/api/sessions/{sid}/registrations/{ticket}/assignment', headers=h, json={'desk_id': desk, 'priority': 7})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(transfer, (second, third)))
    assert [r.status_code for r in responses] == [200, 200]
    rows = db.execute('SELECT desk_id,priority FROM assignments_v3 WHERE ticket=?', (ticket,)).fetchall()
    assert len(rows) == 1 and rows[0] in [(second, 7), (third, 7)]
    assert db.execute('SELECT status FROM tickets_v2 WHERE ticket=?', (ticket,)).fetchone() == ('waiting',)
