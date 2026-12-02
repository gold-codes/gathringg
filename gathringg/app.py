import base64
import hashlib
import io
import ipaddress
import json
import logging
import re
import secrets
import sqlite3
import time
import threading
import asyncio
from contextlib import asynccontextmanager, suppress
from functools import wraps
from pathlib import Path

import qrcode
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).parent
TEMPLATES = {
    'hospital': ('Hospital intake', [('name', 'Patient name', True)]),
    'event': ('Event registration', [('name', 'Name', True), ('event', 'Event or activity', False)]),
    'community': ('Community gathering', [('name', 'Name', True), ('activity', 'Activity or group', False)]),
    'university': ('University registration', [('name', 'Name', True), ('department', 'Department or course', False)]),
    'sports': ('Sports and club activities', [('name', 'Name', True), ('activity', 'Sport or club', False)]),
    'general': ('General registration', [('name', 'Name', True)]),
}


def template_fields(template):
    return [{'id': identifier, 'label': label, 'type': 'text', 'required': required}
            for identifier, label, required in TEMPLATES[template][1]]
DB_HOURS = {24, 48, 72, 168, 336}
RECORD_HOURS = {24, 72, 168, 336, 504}
CLEANUP_INTERVAL = 60
logger = logging.getLogger(__name__)


class BodyLimitMiddleware:
    def __init__(self, app, limit):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        # The host form schema permits 40 fields with 100 long options each.
        # JSON-escaped non-BMP characters can occupy 12 bytes per character.
        limit = self.limit
        if scope['method'] == 'POST':
            if scope['path'] in ('/api/session', '/api/sessions'):
                limit = 6 * 1024 * 1024
            elif scope['path'] == '/api/register' or re.fullmatch(r'/api/sessions/[A-Za-z0-9_-]{32}/register', scope['path'], re.ASCII):
                limit = 1024 * 1024
        body = bytearray()
        while True:
            message = await receive()
            if message['type'] != 'http.request':
                return
            chunk = message.get('body', b'')
            if len(body) + len(chunk) > limit:
                return await Response(status_code=413)(scope, receive, send)
            body.extend(chunk)
            if not message.get('more_body', False):
                break
        body = bytes(body)
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {'type': 'http.request', 'body': body, 'more_body': False}
            return await receive()

        await self.app(scope, replay, send)


class SessionInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    template: str
    database_hours: int = 24
    record_hours: int = 72
    fields: list[dict] | None = None


class Answers(BaseModel):
    answers: dict


class Status(BaseModel):
    status: str


class Accepting(BaseModel):
    accepting: bool


class HostLogin(BaseModel):
    password: str = Field(min_length=1)


def create_app(database: Path, passphrase: str, clock=time.time, *, ticket_origin=None):
    if not passphrase:
        raise ValueError('A passphrase is required')
    if ticket_origin is not None:
        # An explicitly configured RFC1918 IPv4 origin only; it does not grant
        # permission to serve requests from that address or start a listener.
        match = (
            re.fullmatch(
                r'(https?)://([0-9.]+)(?::([0-9]{1,5}))?', ticket_origin, re.ASCII
            )
            if isinstance(ticket_origin, str)
            else None
        )
        try:
            address = ipaddress.IPv4Address(match.group(2)) if match else None
            allowed = address is not None and any(
                address in ipaddress.IPv4Network(net)
                for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')
            )
            if not allowed or (
                match.group(3) is not None and not 1 <= int(match.group(3)) <= 65535
            ):
                raise ValueError
        except ValueError:
            raise ValueError(
                'ticket_origin must be an HTTP(S) RFC1918 IPv4 origin'
            ) from None
    database = Path(database)
    database.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(database, check_same_thread=False)
    try:
        return _create_app_initialized(db, passphrase, clock, ticket_origin)
    except BaseException:
        db.close()
        raise


def _create_app_initialized(db, passphrase, clock, ticket_origin):
    # Never silently upgrade an existing database, including partially created
    # v2 schemas. Only a freshly empty database may be initialized here.
    objects = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
    names = {row[0] for row in objects}
    legacy = bool(names) and names == {'meta', 'registrations'}
    if names and 'meta' in names and (not db.execute("SELECT 1 FROM meta WHERE key='salt'").fetchone() or not db.execute("SELECT 1 FROM meta WHERE key='check'").fetchone()):
        raise RuntimeError('Database key metadata incomplete; migration or offline repair required')
    if names and not legacy:
        if not {'meta', 'registrations', 'sessions_v2', 'tickets_v2', 'gathringg_schema'} <= names:
            raise RuntimeError('Incomplete database schema; offline repair required')
        try:
            versions = db.execute('SELECT version FROM gathringg_schema').fetchall()
        except sqlite3.DatabaseError as exc:
            raise ValueError('Invalid database schema marker') from exc
        if versions not in ([(2,)], [(3,)]):
            raise ValueError('Invalid database schema marker')
        if versions == [(3,)] and not {'desks_v3', 'assignments_v3'} <= names:
            raise RuntimeError('Incomplete v3 database schema; offline repair required')
        if versions == [(2,)] and {'desks_v3', 'assignments_v3'} & names:
            raise RuntimeError('Incomplete v3 database schema; offline repair required')
    db.execute('PRAGMA secure_delete=ON')
    db.executescript(
        'CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value BLOB); CREATE TABLE IF NOT EXISTS registrations (ticket TEXT PRIMARY KEY, created REAL, expires REAL, status TEXT, payload BLOB);'
    )
    salt = db.execute("SELECT value FROM meta WHERE key='salt'").fetchone()
    if not salt:
        salt = (secrets.token_bytes(16),)
        db.execute("INSERT INTO meta VALUES ('salt', ?)", salt)
        db.commit()
    key = base64.urlsafe_b64encode(
        Scrypt(salt=salt[0], length=32, n=2**14, r=8, p=1).derive(passphrase.encode())
    )
    cipher = Fernet(key)
    check = db.execute("SELECT value FROM meta WHERE key='check'").fetchone()
    if check:
        try:
            cipher.decrypt(check[0])
        except InvalidToken as exc:
            raise ValueError('Incorrect passphrase') from exc
    else:
        db.execute(
            "INSERT INTO meta VALUES ('check', ?)", (cipher.encrypt(b'gathringg'),)
        )
        db.commit()
    if not legacy:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS sessions_v2 (id TEXT PRIMARY KEY, expires REAL NOT NULL, payload BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS tickets_v2 (seq INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, ticket TEXT NOT NULL UNIQUE, created REAL NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL, payload BLOB NOT NULL);
        CREATE INDEX IF NOT EXISTS tickets_v2_session ON tickets_v2(session_id, seq);
    ''')
    if not names:
        from .migration import create_v3_tables
        create_v3_tables(db)
        db.execute('CREATE TABLE gathringg_schema (version INTEGER NOT NULL)')
        db.execute('INSERT INTO gathringg_schema VALUES (3)')
        db.commit()
    has_desks = not legacy and bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desks_v3'").fetchone())
    lock = threading.RLock()

    def synchronized(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            with lock:
                try:
                    return fn(*args, **kwargs)
                except BaseException:
                    db.rollback()
                    raise

        return wrapper

    @asynccontextmanager
    async def lifespan(app):
        async def cleanup_loop():
            while True:
                await asyncio.sleep(CLEANUP_INTERVAL)
                try:
                    purge()
                except Exception:
                    logger.error('Background expiry failed; will retry')

        task = asyncio.create_task(cleanup_loop())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(BodyLimitMiddleware, limit=131072)
    host_tokens = {}
    auth_lock = threading.RLock()
    login_attempts = []  # Global and bounded, regardless of client identity.
    app.state.db = db
    app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')

    def save_session(value):
        db.execute(
            "INSERT OR REPLACE INTO meta VALUES ('session', ?)",
            (cipher.encrypt(json.dumps(value).encode()),),
        )
        db.commit()

    def session():
        row = db.execute("SELECT value FROM meta WHERE key='session'").fetchone()
        if not row:
            return None
        return json.loads(cipher.decrypt(row[0]))

    @synchronized
    def purge(now=None):
        if now is None:
            now = clock()
        s = session()
        if s and s['expires'] <= now:
            db.execute('DELETE FROM registrations')
            db.execute("DELETE FROM meta WHERE key='session'")
            s = None
        db.execute('DELETE FROM registrations WHERE expires <= ?', (now,))
        if not legacy:
            if has_desks:
                db.execute('DELETE FROM assignments_v3 WHERE EXISTS (SELECT 1 FROM tickets_v2 t WHERE t.ticket=assignments_v3.ticket AND t.session_id=assignments_v3.session_id AND (t.expires<=? OR t.session_id IN (SELECT id FROM sessions_v2 WHERE expires<=?))) OR session_id IN (SELECT id FROM sessions_v2 WHERE expires<=?)', (now, now, now))
                db.execute('DELETE FROM desks_v3 WHERE session_id IN (SELECT id FROM sessions_v2 WHERE expires<=?)', (now,))
            db.execute('DELETE FROM tickets_v2 WHERE expires<=? OR session_id IN (SELECT id FROM sessions_v2 WHERE expires<=?)', (now, now))
            db.execute('DELETE FROM sessions_v2 WHERE expires<=?', (now,))
        db.commit()
        return s

    purge()

    @app.middleware('http')
    async def guard(request: Request, call_next):
        if legacy and request.url.path.startswith('/api/sessions'):
            return JSONResponse({'detail': 'Offline migration required'}, status_code=503)
        host = request.headers.get('host', '').lower()
        match = re.fullmatch(
            r'(localhost|127\.0\.0\.1|testserver)(?::([0-9]{1,5}))?', host, re.ASCII
        )
        if not match or (
            match.group(2) is not None and not 1 <= int(match.group(2)) <= 65535
        ):
            return Response(status_code=403)
        origin = request.headers.get('origin')
        if origin and origin not in (f'http://{host}', f'https://{host}'):
            return Response(status_code=403)
        # Guard runs outside BodyLimitMiddleware. Authenticate the large host
        # upload before buffering it; the endpoint checks again after reading.
        if request.method == 'POST' and request.url.path in ('/api/session', '/api/sessions'):
            try:
                host_access(request.headers.get('x-host-token'))
            except HTTPException:
                return JSONResponse({'detail': 'Host access required'}, status_code=403)
        purge()
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    def host(token):
        with auth_lock:
            expiry = host_tokens.get(token)
            if expiry is None or expiry <= time.monotonic():
                host_tokens.pop(token, None)
                raise HTTPException(403, 'Host access required')

    host_access = host

    @app.get('/', response_class=HTMLResponse)
    def home():
        return (ROOT / 'static' / 'index.html').read_text(encoding='utf8')

    @app.get('/api/host/visitor-config')
    def visitor_config(x_host_token: str = Header(None)):
        host(x_host_token)
        origin = getattr(app.state, 'visitor_origin', None)
        if origin is None:
            raise HTTPException(503, 'Visitor listener not configured')
        return {'origin': origin}

    @app.post('/api/host/login')
    def host_login(data: HostLogin):
        with auth_lock:
            now = time.monotonic()
            login_attempts[:] = [t for t in login_attempts if now - t < 60]
            if len(login_attempts) >= 5:
                raise HTTPException(429, 'Too many login attempts; try again later')
            login_attempts.append(now)
            candidate = base64.urlsafe_b64encode(
                Scrypt(salt=salt[0], length=32, n=2**14, r=8, p=1).derive(
                    data.password.encode()
                )
            )
            if not secrets.compare_digest(candidate, key):
                raise HTTPException(403, 'Invalid credentials')
            # Bound live tokens as well as their lifetime.
            for old, expiry in list(host_tokens.items()):
                if expiry <= now:
                    del host_tokens[old]
            if len(host_tokens) >= 100:
                del host_tokens[next(iter(host_tokens))]
            token = secrets.token_urlsafe(32)
            host_tokens[token] = time.monotonic() + 8 * 3600
            return {'token': token}

    @app.post('/api/host/logout')
    def host_logout(x_host_token: str = Header(None)):
        with auth_lock:
            host(x_host_token)
            host_tokens.pop(x_host_token, None)
        return {'ok': True}

    @app.get('/api/templates')
    def templates():
        return [{'id': k, 'name': v[0], 'fields': template_fields(k)} for k, v in TEMPLATES.items()]

    @app.get('/api/session')
    @synchronized
    def get_session():
        return purge()

    @app.post('/api/session')
    @synchronized
    def create_session(data: SessionInput, x_host_token: str = Header(None)):
        host(x_host_token)
        if not data.name.strip():
            raise HTTPException(422, 'Session name required')
        if purge():
            raise HTTPException(409, 'End the current session first')
        if (
            data.template not in TEMPLATES
            or data.database_hours not in DB_HOURS
            or data.record_hours not in RECORD_HOURS
        ):
            raise HTTPException(422, 'Invalid template or retention')
        fields = (
            data.fields
            if data.fields is not None
            else template_fields(data.template)[:1]
        )
        validate_fields(fields)
        now = clock()
        value = {
            'id': secrets.token_urlsafe(24),
            'name': data.name,
            'template': data.template,
            'fields': fields,
            'created': now,
            'expires': now + data.database_hours * 3600,
            'record_hours': data.record_hours,
            'accepting': True,
        }
        save_session(value)
        return value

    @app.post('/api/session/accepting')
    @synchronized
    def accepting(data: Accepting, x_host_token: str = Header(None)):
        host(x_host_token)
        s = purge()
        if not s:
            raise HTTPException(404, 'No active session')
        s['accepting'] = data.accepting
        save_session(s)
        return s

    @app.delete('/api/session')
    @synchronized
    def end_session(x_host_token: str = Header(None)):
        host(x_host_token)
        db.execute('DELETE FROM registrations')
        db.execute("DELETE FROM meta WHERE key='session'")
        db.commit()
        return {'ok': True}

    @app.post('/api/register')
    @synchronized
    def register(data: Answers):
        s = purge()
        if not s or not s['accepting']:
            raise HTTPException(409, 'Registration is closed')
        answers = dict(data.answers)
        marker = '__gathringg_session_precondition__'
        if marker in answers:
            expected = answers.pop(marker)
            if not s.get('id') or expected != {
                'name': s['name'], 'created': s['created'], 'id': s['id']
            }:
                raise HTTPException(409, 'Session changed')
        validate_answers(s['fields'], answers)
        now = clock()
        if s['expires'] <= now:
            purge(now)
            raise HTTPException(409, 'Registration is closed')
        ticket = secrets.token_urlsafe(18)
        db.execute(
            'INSERT INTO registrations VALUES (?, ?, ?, ?, ?)',
            (
                ticket,
                now,
                now + s['record_hours'] * 3600,
                'waiting',
                cipher.encrypt(json.dumps(answers).encode()),
            ),
        )
        db.commit()
        return {'ticket': ticket}

    @app.get('/api/ticket/{ticket}')
    @synchronized
    def ticket_status(ticket: str):
        purge()
        now = clock()
        scoped = None if legacy else db.execute(
            'SELECT t.status,t.created,t.seq,t.session_id FROM tickets_v2 t JOIN sessions_v2 s ON s.id=t.session_id WHERE t.ticket=? AND t.expires>? AND s.expires>?',
            (ticket, now, now),
        ).fetchone()
        if scoped:
            assignment = db.execute('SELECT a.desk_id,a.priority,d.name FROM assignments_v3 a JOIN desks_v3 d ON d.session_id=a.session_id AND d.id=a.desk_id WHERE a.ticket=? AND a.session_id=?', (ticket, scoped[3])).fetchone() if has_desks else None
            if assignment:
                position = db.execute("SELECT COUNT(*) FROM tickets_v2 t JOIN assignments_v3 a ON a.ticket=t.ticket AND a.session_id=t.session_id WHERE t.session_id=? AND a.desk_id=? AND t.status='waiting' AND t.expires>? AND (a.priority>? OR (a.priority=? AND t.seq<=?))", (scoped[3], assignment[0], now, assignment[1], assignment[1], scoped[2])).fetchone()[0] if scoped[0] == 'waiting' else None
                return {'status': scoped[0], 'position': position, 'desk_name': cipher.decrypt(assignment[2]).decode()}
            position = db.execute(
                ("SELECT COUNT(*) FROM tickets_v2 t WHERE t.session_id=? AND t.status='waiting' AND t.expires>? AND (t.created<? OR (t.created=? AND t.seq<=?))" + (" AND NOT EXISTS (SELECT 1 FROM assignments_v3 a WHERE a.session_id=t.session_id AND a.ticket=t.ticket)" if has_desks else "")),
                (scoped[3], now, scoped[1], scoped[1], scoped[2]),
            ).fetchone()[0] if scoped[0] == 'waiting' else None
            return {'status': scoped[0], 'position': position}
        row = db.execute(
            'SELECT status, created, rowid FROM registrations WHERE ticket=?', (ticket,)
        ).fetchone()
        if not row:
            raise HTTPException(404, 'Ticket not found')
        position = (
            db.execute(
                "SELECT COUNT(*) FROM registrations WHERE status='waiting' AND (created<? OR (created=? AND rowid<=?))",
                (row[1], row[1], row[2]),
            ).fetchone()[0]
            if row[0] == 'waiting'
            else None
        )
        return {'status': row[0], 'position': position}

    @app.get('/api/ticket/{ticket}/qr')
    @synchronized
    def ticket_qr(ticket: str, request: Request):
        ticket_status(ticket)
        origin = (
            ticket_origin
            or request.scope.get('gathringg.visitor_origin')
            or f"{request.scope['scheme']}://{request.headers['host'].lower()}"
        )
        image = qrcode.make(origin + '/?ticket=' + ticket)
        out = io.BytesIO()
        image.save(out, format='PNG')
        return Response(out.getvalue(), media_type='image/png')

    @app.get('/api/registrations')
    @synchronized
    def registrations(x_host_token: str = Header(None)):
        host(x_host_token)
        purge()
        rows = db.execute(
            'SELECT ticket, created, expires, status, payload FROM registrations ORDER BY created, rowid'
        ).fetchall()
        return [
            {
                'ticket': r[0],
                'created': r[1],
                'expires': r[2],
                'status': r[3],
                'answers': json.loads(cipher.decrypt(r[4])),
            }
            for r in rows
        ]

    @app.post('/api/registrations/{ticket}/status')
    @synchronized
    def set_status(ticket: str, data: Status, x_host_token: str = Header(None)):
        host(x_host_token)
        if data.status not in ('waiting', 'called', 'completed'):
            raise HTTPException(422, 'Invalid status')
        purge()
        if not db.execute(
            'UPDATE registrations SET status=? WHERE ticket=?', (data.status, ticket)
        ).rowcount:
            raise HTTPException(404)
        db.commit()
        return {'status': data.status}

    from .multi_session import install
    install(app, db, cipher, clock, synchronized, host, SessionInput, Answers,
            Accepting, Status, TEMPLATES, template_fields, validate_fields,
            validate_answers, DB_HOURS, RECORD_HOURS, has_desks)
    from .service_desks import install as install_desks
    install_desks(app, db, cipher, clock, synchronized, host)
    from .visitor import VisitorGate

    app.state.visitor_app = VisitorGate(app)
    return app


def validate_fields(fields):
    if not isinstance(fields, list) or not 1 <= len(fields) <= 40:
        raise HTTPException(422, 'Provide 1 to 40 fields')
    seen = set()
    for f in fields:
        if (
            not isinstance(f, dict)
            or not isinstance(f.get('id'), str)
            or not f['id'].isalnum()
            or len(f['id']) > 120
            or f['id'] in seen
            or not isinstance(f.get('label'), str)
            or not f['label'].strip()
            or len(f['label']) > 120
            or f.get('type')
            not in ('text', 'textarea', 'number', 'date', 'dropdown', 'checkbox', 'radio')
            or not isinstance(f.get('required'), bool)
            or ('description' in f and (not isinstance(f['description'], str) or len(f['description']) > 500))
        ):
            raise HTTPException(422, 'Invalid field')
        if f['type'] in ('dropdown', 'radio') and (
            not isinstance(f.get('options'), list)
            or not 1 <= len(f['options']) <= 100
            or any(
                not isinstance(o, str) or not o.strip() or len(o) > 120
                for o in f['options']
            )
        ):
            raise HTTPException(422, 'Invalid options')
        seen.add(f['id'])


def validate_answers(fields, answers):
    from datetime import date

    if set(answers) - {f['id'] for f in fields}:
        raise HTTPException(422, 'Unknown field')
    for f in fields:
        value = answers.get(f['id'])
        if (
            value is None
            or (isinstance(value, str) and not value.strip())
            or (f['type'] == 'checkbox' and value is False)
        ):
            if f['required']:
                raise HTTPException(422, 'Required field missing')
            continue
        if f['type'] == 'checkbox':
            if not isinstance(value, bool):
                raise HTTPException(422, 'Invalid checkbox')
        elif not isinstance(value, str) or len(value) > 2000:
            raise HTTPException(422, 'Invalid value')
        elif f['type'] in ('dropdown', 'radio') and value not in f['options']:
            raise HTTPException(422, 'Invalid option')
        elif f['type'] == 'number':
            try:
                import math

                if not math.isfinite(float(value)):
                    raise ValueError()
            except ValueError:
                raise HTTPException(422, 'Invalid number')
        elif f['type'] == 'date':
            try:
                date.fromisoformat(value)
            except ValueError:
                raise HTTPException(422, 'Invalid date')
