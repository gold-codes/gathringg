from test_service_desks_api import env, session, create_desk, register, assign


def test_direct_call_respects_priority_and_fifo(env):
    c, h, _, _ = env
    s = session(c, h); d = create_desk(c, h, s)
    low, high, tied = [register(c, s, str(i)) for i in range(3)]
    for ticket, priority in [(low, 0), (high, 5), (tied, 5)]:
        assert assign(c, h, s, ticket, d, priority).status_code == 200
    def call(ticket):
        return c.post(f'/api/sessions/{s}/registrations/{ticket}/status', headers=h, json={'status': 'called'})
    assert call(low).status_code == 409
    assert call(tied).status_code == 409
    assert call(high).status_code == 200


def test_unassigned_position_excludes_assigned(env):
    c, h, _, _ = env
    s = session(c, h); d = create_desk(c, h, s)
    assigned, first, second = [register(c, s, str(i)) for i in range(3)]
    assert assign(c, h, s, assigned, d).status_code == 200
    assert c.get('/api/ticket/' + first).json()['position'] == 1
    assert c.get('/api/ticket/' + second).json()['position'] == 2


def test_v3_unassigned_transitions(env):
    c, h, _, _ = env
    s = session(c, h); t = register(c, s)
    url = f'/api/sessions/{s}/registrations/{t}/status'
    def change(status):
        return c.post(url, headers=h, json={'status': status})
    assert change('completed').status_code == 409
    assert change('called').status_code == 200
    assert change('completed').status_code == 409
    assert change('in_service').status_code == 200
    assert change('completed').status_code == 200
    assert change('called').status_code == 409
