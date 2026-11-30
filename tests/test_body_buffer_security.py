import asyncio
import tracemalloc

from gathringg.app import BodyLimitMiddleware, create_app


def test_fragmented_body_buffer_memory_is_bounded():
    async def run():
        count = 300000
        calls = 0
        async def receive():
            nonlocal calls
            calls += 1
            return {'type': 'http.request', 'body': b'x', 'more_body': calls < count}
        async def downstream(scope, receive, send):
            message = await receive()
            assert message['body'] == b'x' * count
        middleware = BodyLimitMiddleware(downstream, 400000)
        tracemalloc.start()
        await middleware({'type': 'http', 'method': 'POST', 'path': '/other'}, receive, None)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert peak < 2_000_000
    asyncio.run(run())


def test_unauthorized_host_session_does_not_read_body(tmp_path):
    app = create_app(tmp_path / 'security.db', 'fictional passphrase')
    async def run():
        reads = 0
        sent = []
        async def receive():
            nonlocal reads
            reads += 1
            raise AssertionError('unauthorized body was read')
        async def send(message):
            sent.append(message)
        scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
                 'method': 'POST', 'scheme': 'http', 'path': '/api/session',
                 'raw_path': b'/api/session', 'query_string': b'',
                 'headers': [(b'host', b'testserver')], 'client': ('127.0.0.1', 1),
                 'server': ('testserver', 80)}
        await app(scope, receive, send)
        assert reads == 0
        assert sent[0]['status'] == 403
    asyncio.run(run())


def test_concurrent_fragmented_empty_and_boundary_bodies():
    async def run_case(parts, expected, status=None):
        index = 0
        captured, sent = [], []
        async def receive():
            nonlocal index
            await asyncio.sleep(0)
            part = parts[index]
            index += 1
            return {'type': 'http.request', 'body': part, 'more_body': index < len(parts)}
        async def send(message):
            sent.append(message)
        async def downstream(scope, receive, send):
            captured.append((await receive())['body'])
        middleware = BodyLimitMiddleware(downstream, 4)
        await middleware({'type': 'http', 'method': 'POST', 'path': '/other'}, receive, send)
        assert captured == ([] if status else [expected])
        if status:
            assert sent[0]['status'] == status
    async def run():
        await asyncio.gather(run_case([b'', b'a', b'', b'bcd', b''], b'abcd'),
                             run_case([b''], b''),
                             run_case([b'ab', b'cde'], None, 413),
                             run_case([b'xy', b'z'], b'xyz'))
    asyncio.run(run())
