from fastapi.testclient import TestClient
from starlette.responses import Response
from gathringg.visitor import VisitorGate


def test_visitor_gate_allows_only_scoped_public_routes():
    async def inner(scope, receive, send):
        await Response(status_code=204)(scope, receive, send)

    visitor = TestClient(VisitorGate(inner))
    sid = 'A' * 32
    assert visitor.get('/api/sessions/' + sid).status_code == 204
    assert visitor.post('/api/sessions/' + sid + '/register').status_code == 204
    assert visitor.get('/api/sessions/' + sid + '/registrations').status_code == 404
    assert visitor.post('/api/sessions/' + sid + '/accepting').status_code == 404
    assert visitor.get('/api/sessions/not-valid').status_code == 404
    assert visitor.get('/api/sessions/' + sid, headers={'x-host-token': 'x'}).status_code == 403