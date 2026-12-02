import concurrent.futures
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def env(tmp_path, monkeypatch):
    import gathringg.multi_session as multi
    from gathringg.app import create_app
    original = multi.install
    def install(app, db, cipher, clock, synchronized, host, *args):
        original(app, db, cipher, clock, synchronized, host, *args)
        from gathringg.service_desks import install as install_desks
        install_desks(app, db, cipher, clock, synchronized, host)
    monkeypatch.setattr(multi, 'install', install)
    now = [1000.0]
    app = create_app(tmp_path / 'test.db', 'pass', clock=lambda: now[0])
    client = TestClient(app)
    token = client.post('/api/host/login', json={'password': 'pass'}).json()['token']
    headers = {'x-host-token': token}
    return client, headers, app.state.db, now


def test_create_and_list_desks_encrypted(env):
    client, headers, db, _ = env
    sid = client.post('/api/sessions', json={'name': 'Test', 'template': 'general'}, headers=headers).json()['id']
    url = f'/api/sessions/{sid}/desks'
    assert client.get(url).status_code == 403
    response = client.post(url, json={'name': 'Desk A'}, headers=headers)
    assert response.status_code == 200
    desk = response.json()
    assert desk['name'] == 'Desk A' and desk['enabled'] is True
    assert client.get(url, headers=headers).json()[0]['id'] == desk['id']
    assert b'Desk A' not in db.execute('SELECT name FROM desks_v3').fetchone()[0]


def session(c, h):
    return c.post('/api/sessions', json={'name': 'Test', 'template': 'general'}, headers=h).json()['id']


def create_desk(c, h, s, name='Desk A'):
    return c.post(f'/api/sessions/{s}/desks', json={'name': name}, headers=h).json()['id']


def register(c, s, name='Alice'):
    return c.post(f'/api/sessions/{s}/register', json={'answers': {'name': name}}).json()['ticket']


def assign(c, h, s, t, d, priority=0):
    return c.post(f'/api/sessions/{s}/registrations/{t}/assignment', json={'desk_id': d, 'priority': priority}, headers=h)


def test_priority_occupancy_transfer_and_disable(env):
    c, h, db, _ = env
    s = session(c, h)
    d, other = create_desk(c, h, s), create_desk(c, h, s, 'Other')
    first, second, third = [register(c, s, str(n)) for n in range(3)]
    for t, p in [(first, 1), (second, 5), (third, 5)]:
        assert assign(c, h, s, t, d, p).status_code == 200
    call = f'/api/sessions/{s}/desks/{d}/call-next'
    assert c.post(call, headers=h).json()['ticket'] == second
    assert c.post(call, headers=h).status_code == 409
    assert c.patch(f'/api/sessions/{s}/desks/{d}', json={'enabled': False}, headers=h).status_code == 409
    assert assign(c, h, s, second, other).json()['status'] == 'waiting'
    assert c.post(call, headers=h).json()['ticket'] == third
    assert db.execute('SELECT COUNT(*) FROM assignments_v3').fetchone()[0] == 3
    assert c.get(f'/api/sessions/{s}/desks', headers=h).json()[0]['counts'] == {'waiting': 1, 'called': 1, 'in_service': 0}


def test_isolation_expiry_validation_and_rollback(env):
    c, h, db, now = env
    a, b = session(c, h), session(c, h)
    da, dbid = create_desk(c, h, a), create_desk(c, h, b)
    t = register(c, a)
    assert assign(c, h, a, t, dbid).status_code == 404
    assert assign(c, h, b, t, dbid).status_code == 404
    assert assign(c, h, a, t, da, True).status_code == 422
    assert c.patch(f'/api/sessions/{a}/desks/{da}', json={'name': '  '}, headers=h).status_code == 422
    assert assign(c, h, a, t, da).status_code == 200
    assert c.patch(f'/api/sessions/{a}/desks/{da}', json={'enabled': False, 'name': 'Changed'}, headers=h).status_code == 409
    assert c.get(f'/api/sessions/{a}/desks', headers=h).json()[0]['name'] == 'Desk A'
    db.execute('UPDATE tickets_v2 SET expires=? WHERE ticket=?', (now[0], t)); db.commit()
    assert c.post(f'/api/sessions/{a}/desks/{da}/call-next', headers=h).status_code == 409
    assert c.patch(f'/api/sessions/{a}/desks/{da}', json={'enabled': False}, headers=h).status_code == 200
    assert assign(c, h, a, t, da).status_code == 409
    db.execute('UPDATE sessions_v2 SET expires=? WHERE id=?', (now[0], a)); db.commit()
    assert c.get(f'/api/sessions/{a}/desks', headers=h).status_code == 404


def test_concurrent_calls_only_one_wins(env):
    c, h, _, _ = env
    s = session(c, h); d = create_desk(c, h, s)
    for n in range(4):
        assert assign(c, h, s, register(c, s, str(n)), d).status_code == 200
    url = f'/api/sessions/{s}/desks/{d}/call-next'
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: c.post(url, headers=h).status_code, range(4)))
    assert sorted(results) == [200, 409, 409, 409]


def test_v2_migration_required(env):
    c, h, db, _ = env
    s = session(c, h)
    db.execute('UPDATE gathringg_schema SET version=2'); db.commit()
    response = c.get(f'/api/sessions/{s}/desks', headers=h)
    assert response.status_code == 409 and response.json()['detail'] == 'Migration required'
