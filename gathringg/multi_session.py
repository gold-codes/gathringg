"""Session-scoped API, sharing the application's encryption and database lock."""
import json
import secrets
from fastapi import Header, HTTPException


def install(app, db, cipher, clock, synchronized, host, SessionInput, Answers, Accepting, Status, templates, template_fields, validate_fields, validate_answers, db_hours, record_hours, has_desks=False):
    def get(session_id, now=None):
        if now is None:
            now = clock()
        row = db.execute('SELECT payload FROM sessions_v2 WHERE id=? AND expires>?', (session_id, now)).fetchone()
        if not row:
            raise HTTPException(404, 'Session not found')
        return json.loads(cipher.decrypt(row[0]))

    @app.get('/api/sessions')
    @synchronized
    def list_sessions(x_host_token: str = Header(None)):
        host(x_host_token)
        return [json.loads(cipher.decrypt(r[0])) for r in db.execute('SELECT payload FROM sessions_v2 WHERE expires>? ORDER BY rowid', (clock(),))]

    @app.post('/api/sessions')
    @synchronized
    def create(data: SessionInput, x_host_token: str = Header(None)):
        host(x_host_token)
        if not data.name.strip() or data.template not in templates or data.database_hours not in db_hours or data.record_hours not in record_hours:
            raise HTTPException(422, 'Invalid session')
        fields = data.fields if data.fields is not None else template_fields(data.template)[:1]
        validate_fields(fields)
        now = clock()
        value = {'id': secrets.token_urlsafe(24), 'name': data.name, 'template': data.template, 'fields': fields, 'created': now, 'expires': now + data.database_hours * 3600, 'record_hours': data.record_hours, 'accepting': True}
        db.execute('INSERT INTO sessions_v2 VALUES (?,?,?)', (value['id'], value['expires'], cipher.encrypt(json.dumps(value).encode())))
        db.commit()
        return value

    @app.get('/api/sessions/{session_id}')
    @synchronized
    def read(session_id: str):
        return get(session_id)

    @app.post('/api/sessions/{session_id}/accepting')
    @synchronized
    def accepting(session_id: str, data: Accepting, x_host_token: str = Header(None)):
        host(x_host_token)
        db.execute('BEGIN IMMEDIATE')
        value = get(session_id)
        value['accepting'] = data.accepting
        db.execute('UPDATE sessions_v2 SET payload=? WHERE id=?', (cipher.encrypt(json.dumps(value).encode()), session_id))
        db.commit()
        return value

    @app.delete('/api/sessions/{session_id}')
    @synchronized
    def delete(session_id: str, x_host_token: str = Header(None)):
        host(x_host_token)
        db.execute('BEGIN IMMEDIATE')
        get(session_id)
        if has_desks:
            db.execute('DELETE FROM assignments_v3 WHERE session_id=?', (session_id,))
            db.execute('DELETE FROM desks_v3 WHERE session_id=?', (session_id,))
        db.execute('DELETE FROM tickets_v2 WHERE session_id=?', (session_id,))
        db.execute('DELETE FROM sessions_v2 WHERE id=?', (session_id,))
        db.commit()
        return {'ok': True}

    @app.post('/api/sessions/{session_id}/register')
    @synchronized
    def register(session_id: str, data: Answers):
        db.execute('BEGIN IMMEDIATE')
        now = clock()
        value = get(session_id, now)
        if not value['accepting']:
            raise HTTPException(409, 'Registration is closed')
        answers = dict(data.answers)
        marker_key = '__gathringg_session_precondition__'
        marker_present = marker_key in answers
        marker = answers.pop(marker_key, None)
        if marker_present and marker != {'name': value['name'], 'created': value['created'], 'id': value['id']}:
            raise HTTPException(409, 'Session changed')
        validate_answers(value['fields'], answers)
        ticket = secrets.token_urlsafe(18)
        db.execute('INSERT INTO tickets_v2 (session_id,ticket,created,expires,status,payload) VALUES (?,?,?,?,?,?)', (session_id, ticket, now, now + value['record_hours'] * 3600, 'waiting', cipher.encrypt(json.dumps(answers).encode())))
        db.commit()
        return {'ticket': ticket}

    @app.get('/api/sessions/{session_id}/registrations')
    @synchronized
    def registrations(session_id: str, x_host_token: str = Header(None)):
        host(x_host_token)
        db.execute('BEGIN')
        now = clock()
        get(session_id, now)
        if has_desks:
            rows = db.execute('SELECT t.ticket,t.created,t.expires,t.status,t.payload,a.desk_id,a.priority,d.name FROM tickets_v2 t LEFT JOIN assignments_v3 a ON a.ticket=t.ticket AND a.session_id=t.session_id LEFT JOIN desks_v3 d ON d.session_id=a.session_id AND d.id=a.desk_id WHERE t.session_id=? AND t.expires>? ORDER BY t.created,t.seq', (session_id, now))
            result = [{'ticket': r[0], 'created': r[1], 'expires': r[2], 'status': r[3], 'answers': json.loads(cipher.decrypt(r[4])), 'desk_id': r[5], 'priority': r[6], 'desk_name': cipher.decrypt(r[7]).decode() if r[7] is not None else None} for r in rows]
        else:
            rows = db.execute('SELECT ticket,created,expires,status,payload FROM tickets_v2 WHERE session_id=? AND expires>? ORDER BY created,seq', (session_id, now))
            result = [{'ticket': r[0], 'created': r[1], 'expires': r[2], 'status': r[3], 'answers': json.loads(cipher.decrypt(r[4]))} for r in rows]
        db.commit()
        return result

    @app.post('/api/sessions/{session_id}/registrations/{ticket}/status')
    @synchronized
    def status(session_id: str, ticket: str, data: Status, x_host_token: str = Header(None)):
        host(x_host_token)
        if data.status not in ('waiting', 'called', 'in_service', 'completed'):
            raise HTTPException(422, 'Invalid status')
        db.execute('BEGIN IMMEDIATE')
        now = clock()
        get(session_id, now)
        row = db.execute('SELECT status FROM tickets_v2 WHERE session_id=? AND ticket=? AND expires>?', (session_id, ticket, now)).fetchone()
        if not row:
            raise HTTPException(404, 'Ticket not found')
        assignment = db.execute('SELECT desk_id FROM assignments_v3 WHERE session_id=? AND ticket=?', (session_id, ticket)).fetchone() if has_desks else None
        if has_desks:
            transitions = {'waiting': {'called'}, 'called': {'waiting', 'in_service'}, 'in_service': {'completed'}, 'completed': set()}
            if data.status != row[0] and data.status not in transitions.get(row[0], set()):
                raise HTTPException(409, 'Invalid status transition')
            if assignment and data.status in ('called', 'in_service') and db.execute("SELECT 1 FROM tickets_v2 t JOIN assignments_v3 a ON a.ticket=t.ticket AND a.session_id=t.session_id WHERE t.session_id=? AND a.desk_id=? AND t.ticket<>? AND t.expires>? AND t.status IN ('called','in_service') LIMIT 1", (session_id, assignment[0], ticket, now)).fetchone():
                raise HTTPException(409, 'Desk is busy')
            if assignment and row[0] == 'waiting' and data.status == 'called':
                first = db.execute("SELECT t.ticket FROM tickets_v2 t JOIN assignments_v3 a ON a.ticket=t.ticket AND a.session_id=t.session_id WHERE t.session_id=? AND a.desk_id=? AND t.expires>? AND t.status='waiting' ORDER BY a.priority DESC,t.seq ASC LIMIT 1", (session_id, assignment[0], now)).fetchone()
                if not first or first[0] != ticket:
                    raise HTTPException(409, 'Another ticket is next')
        elif data.status == 'in_service':
            raise HTTPException(422, 'Invalid status')
        changed = db.execute('UPDATE tickets_v2 SET status=? WHERE session_id=? AND ticket=? AND expires>?', (data.status, session_id, ticket, now)).rowcount
        if not changed:
            raise HTTPException(404, 'Ticket not found')
        db.commit()
        return {'status': data.status}
