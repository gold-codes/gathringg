from fastapi.testclient import TestClient
from gathringg.app import create_app


def test_shared_visitor_asset_is_explicitly_served_by_gate(tmp_path):
    client = TestClient(create_app(tmp_path / 'asset.db', 'password').state.visitor_app)
    response = client.get('/static/visitor-shared.js')
    assert response.status_code == 200
    assert 'VisitorShared' in response.text
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert client.post('/static/visitor-shared.js').status_code == 404
    assert client.get('/static/app.js').status_code == 404


def test_visitor_interface_shares_state_but_blocks_admin(tmp_path):
    app = create_app(tmp_path / 'db', 'password')
    visitor = TestClient(app.state.visitor_app)
    admin = TestClient(app)
    token = admin.post('/api/host/login', json={'password': 'password'}).json()['token']
    assert (
        admin.post(
            '/api/session',
            json={'name': 'Event', 'template': 'event'},
            headers={'x-host-token': token},
        ).status_code
        == 200
    )
    assert visitor.get('/api/session').json()['name'] == 'Event'
    ticket = visitor.post(
        '/api/register', json={'answers': {'name': 'Visitor'}}
    ).json()['ticket']
    assert visitor.get('/api/ticket/' + ticket).json()['status'] == 'waiting'
    assert visitor.get('/api/ticket/' + ticket + '/qr').status_code == 200
    assert (
        admin.get('/api/registrations', headers={'x-host-token': token}).json()[0][
            'ticket'
        ]
        == ticket
    )
    for path, method in [
        ('/api/host/login', 'POST'),
        ('/api/registrations', 'GET'),
        ('/api/session', 'POST'),
        ('/static/app.js', 'GET'),
        ('/docs', 'GET'),
    ]:
        assert visitor.request(method, path).status_code in (403, 404, 405)
        assert visitor.request(
            method, path, headers={'x-host-token': token}
        ).status_code in (403, 404, 405)
    html = visitor.get('/').text
    assert 'Host dashboard' not in html and '/static/visitor.js' in html


def test_visitor_rejects_spoofing_and_auth_headers(tmp_path):
    client = TestClient(create_app(tmp_path / 'db', 'password').state.visitor_app)
    for headers in (
        {'host': 'evil.example'},
        {'origin': 'http://evil.example'},
        {'x-host-token': 'secret'},
        {'authorization': 'Bearer secret'},
        {'x-forwarded-host': 'localhost'},
        {'cookie': 'secret=x'},
    ):
        assert client.get('/api/session', headers=headers).status_code == 403
    for path in (
        '/api/session/',
        '/api/session%2f',
        '/api/%73ession',
        '/api/host/login',
        '/static/style.css',
        '/static/visitor.html',
        '/api/ticket/foo',
        '/api/ticket/' + 'a' * 24 + '/qr/',
    ):
        assert client.get(path).status_code in (403, 404)
    for method in ('POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS'):
        assert client.request(method, '/api/session').status_code == 404


def test_cli_exposes_separate_visitor_port_and_ticket_origin():
    import subprocess, sys

    result = subprocess.run(
        [sys.executable, '-m', 'gathringg', '--help'],
        capture_output=True,
        text=True,
        check=True,
    )
    assert '--visitor-port' in result.stdout
    assert '--ticket-origin' in result.stdout


def test_configured_network_visitor_allows_only_exact_authority(tmp_path):
    from gathringg.visitor import VisitorGate

    app = create_app(tmp_path / 'network.db', 'password')
    visitor = TestClient(
        VisitorGate(app, authority='192.168.50.1:8001'),
        base_url='http://192.168.50.1:8001',
    )
    assert visitor.get('/api/session').status_code == 200
    assert (
        visitor.get(
            '/api/session', headers={'origin': 'http://192.168.50.1:8001'}
        ).status_code
        == 200
    )
    for headers in (
        {'host': '192.168.50.2:8001'},
        {'host': 'localhost:8001'},
        {'origin': 'http://evil.example'},
        {'origin': 'https://192.168.50.1:8001'},
    ):
        assert visitor.get('/api/session', headers=headers).status_code == 403
    assert (
        visitor.post('/api/host/login', json={'password': 'password'}).status_code
        == 404
    )


def test_network_bind_requires_private_specific_address_and_insecure_opt_in():
    import pytest
    from gathringg.__main__ import validate_visitor_bind

    assert validate_visitor_bind('127.0.0.1', False) == '127.0.0.1'
    assert validate_visitor_bind('192.168.50.1', True) == '192.168.50.1'
    for address in (
        '0.0.0.0',
        '8.8.8.8',
        'localhost',
        '127.0.0.2',
        '169.254.1.1',
        '::1',
    ):
        with pytest.raises(ValueError):
            validate_visitor_bind(address, True)
    with pytest.raises(ValueError):
        validate_visitor_bind('192.168.50.1', False)


def test_actual_listeners_separate_visitor_and_admin(tmp_path):
    import socket, threading, time
    import httpx, uvicorn
    from gathringg.visitor import VisitorGate

    app = create_app(tmp_path / 'socket.db', 'password')
    sockets = []
    for _ in range(2):
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen(128)
        sockets.append(sock)
    admin_port, visitor_port = [s.getsockname()[1] for s in sockets]
    gate = VisitorGate(app, authority=f'127.0.0.1:{visitor_port}')
    servers = [
        uvicorn.Server(
            uvicorn.Config(
                target, log_level='critical', access_log=False, proxy_headers=False
            )
        )
        for target in (app, gate)
    ]
    threads = [
        threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        for server, sock in zip(servers, sockets)
    ]
    try:
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 10
        while not all(s.started for s in servers) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert all(s.started for s in servers)
        with httpx.Client(trust_env=False, timeout=5) as client:
            admin = f'http://127.0.0.1:{admin_port}'
            visitor = f'http://127.0.0.1:{visitor_port}'
            token = client.post(
                admin + '/api/host/login', json={'password': 'password'}
            ).json()['token']
            assert (
                client.post(
                    admin + '/api/session',
                    json={'name': 'Event', 'template': 'event'},
                    headers={'x-host-token': token},
                ).status_code
                == 200
            )
            assert client.get(visitor + '/api/session').json()['name'] == 'Event'
            ticket = client.post(
                visitor + '/api/register', json={'answers': {'name': 'Visitor'}}
            ).json()['ticket']
            assert (
                client.get(visitor + '/api/ticket/' + ticket).json()['status']
                == 'waiting'
            )
            assert (
                client.get(
                    admin + '/api/registrations', headers={'x-host-token': token}
                ).json()[0]['ticket']
                == ticket
            )
            for method, path in [
                ('POST', '/api/host/login'),
                ('GET', '/api/registrations'),
                ('POST', '/api/session'),
                ('GET', '/static/app.js'),
            ]:
                assert client.request(method, visitor + path).status_code == 404
            assert (
                client.get(
                    visitor + '/api/session',
                    headers={'Host': f'127.0.0.1:{admin_port}'},
                ).status_code
                == 403
            )
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(timeout=10)
        for sock in sockets:
            sock.close()
    assert not any(thread.is_alive() for thread in threads)
