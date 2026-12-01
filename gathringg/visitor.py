import re
from pathlib import Path

from fastapi.responses import Response

ROOT = Path(__file__).parent / 'static'
TICKET = re.compile(r'/api/ticket/[A-Za-z0-9_-]{24}(?:/qr)?', re.ASCII)
SESSION = re.compile(r'/api/sessions/[A-Za-z0-9_-]{32}', re.ASCII)
SESSION_REGISTER = re.compile(r'/api/sessions/[A-Za-z0-9_-]{32}/register', re.ASCII)
HOST = re.compile(r'(?:localhost|127\.0\.0\.1|testserver)(?::([0-9]{1,5}))?', re.ASCII)
ASSETS = {
    '/': ('visitor.html', 'text/html'),
    '/static/visitor.js': ('visitor.js', 'application/javascript'),
    '/static/visitor-shared.js': ('visitor-shared.js', 'application/javascript'),
    '/static/visitor.css': ('visitor.css', 'text/css'),
}


class VisitorGate:
    def __init__(self, app, authority=None):
        self.app = app
        self.authority = authority

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'lifespan':
            while True:
                message = await receive()
                if message['type'] == 'lifespan.startup':
                    await send({'type': 'lifespan.startup.complete'})
                elif message['type'] == 'lifespan.shutdown':
                    await send({'type': 'lifespan.shutdown.complete'})
                    return
        if scope['type'] != 'http':
            if scope['type'] == 'websocket':
                await send({'type': 'websocket.close', 'code': 1008})
            return
        path = scope.get('path', '')
        raw = scope.get('raw_path')
        headers = scope.get('headers', [])
        hosts = [v.decode('latin1').lower() for k, v in headers if k.lower() == b'host']
        origins = [v.decode('latin1') for k, v in headers if k.lower() == b'origin']
        match = HOST.fullmatch(hosts[0]) if len(hosts) == 1 else None
        valid_host = (
            (len(hosts) == 1 and hosts[0] == self.authority)
            if self.authority
            else bool(
                match and (match.group(1) is None or 1 <= int(match.group(1)) <= 65535)
            )
        )
        forbidden = {
            b'authorization',
            b'x-host-token',
            b'cookie',
            b'proxy-authorization',
            b'forwarded',
            b'x-forwarded-host',
            b'x-forwarded-proto',
            b'x-original-url',
            b'x-rewrite-url',
        }
        if (
            not valid_host
            or len(origins) > 1
            or (origins and origins[0] != f"{scope['scheme']}://{hosts[0]}")
            or any(k.lower() in forbidden for k, _ in headers)
            or scope.get('root_path')
            or raw is None
            or raw != path.encode('utf-8')
        ):
            return await Response(status_code=403)(scope, receive, send)
        method = scope['method']
        if path in ASSETS and method == 'GET':
            filename, media = ASSETS[path]
            response = Response(
                (ROOT / filename).read_bytes(),
                media_type=media,
                headers={
                    'Cache-Control': 'no-store',
                    'X-Content-Type-Options': 'nosniff',
                    'Content-Security-Policy': "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'",
                },
            )
            return await response(scope, receive, send)
        allowed = (
            method == 'GET' and (path == '/api/session' or TICKET.fullmatch(path) or SESSION.fullmatch(path))
        ) or (method == 'POST' and (path == '/api/register' or SESSION_REGISTER.fullmatch(path)))
        if not allowed:
            return await Response(status_code=404)(scope, receive, send)
        if self.authority:
            # The visitor gate has already validated the external authority.
            # The inner application remains loopback-only and sees no client-supplied proxy headers.
            scope = dict(scope)
            scope['gathringg.visitor_origin'] = f"{scope['scheme']}://{self.authority}"
            scope['headers'] = [
                (
                    k,
                    (
                        b'127.0.0.1'
                        if k.lower() == b'host'
                        else b'http://127.0.0.1' if k.lower() == b'origin' else v
                    ),
                )
                for k, v in headers
            ]
        await self.app(scope, receive, send)
