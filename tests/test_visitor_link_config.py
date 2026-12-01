import asyncio
from fastapi.testclient import TestClient
from gathringg.app import create_app
from gathringg.__main__ import serve


def test_listener_configuration_is_authenticated_and_uses_serve_arguments(tmp_path, monkeypatch):
    import gathringg.__main__ as main
    app = create_app(tmp_path / 'db', 'password')
    class Server:
        def __init__(self, config): self.should_exit = False
        async def serve(self): pass
    monkeypatch.setattr(main.uvicorn, 'Server', Server)
    client = TestClient(app)
    token = client.post('/api/host/login', json={'password': 'password'}).json()['token']
    assert client.get('/api/host/visitor-config', headers={'x-host-token': token}).status_code == 503
    asyncio.run(serve(app, 39321, 45678))
    headers = {'x-host-token': token}
    assert client.get('/api/host/visitor-config').status_code == 403
    assert client.get('/api/host/visitor-config', headers=headers).json() == {'origin': 'http://127.0.0.1:45678'}
    assert client.get('/api/host/visitor-config', headers={**headers, 'host': 'evil.example'}).status_code == 403
    visitor = TestClient(app.state.visitor_app, base_url='http://127.0.0.1:45678')
    assert visitor.get('/api/host/visitor-config', headers=headers).status_code in (403, 404)
