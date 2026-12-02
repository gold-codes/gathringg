"""Host-only, session-scoped service desk routing."""
import secrets
from contextlib import contextmanager

from fastapi import Header, HTTPException
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr


class DeskCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: StrictStr


class DeskPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: StrictStr | None = None
    enabled: StrictBool | None = None


class Assignment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    desk_id: StrictStr | None
    priority: StrictInt


def install(app, db, cipher, clock, synchronized, host):
    @contextmanager
    def transaction():
        try:
            db.execute('BEGIN IMMEDIATE')
            yield
            db.commit()
        except BaseException:
            db.rollback()
            raise

    def check_session(sid, now):
        if db.execute('SELECT version FROM gathringg_schema').fetchall() != [(3,)]:
            raise HTTPException(409, 'Migration required')
        if not db.execute('SELECT 1 FROM sessions_v2 WHERE id=? AND expires>?', (sid, now)).fetchone():
            raise HTTPException(404, 'Session not found')

    def valid_name(name):
        if not name or not name.strip() or len(name) > 200:
            raise HTTPException(422, 'Invalid desk name')
        return name.strip()

    def desk(sid, did):
        row = db.execute('SELECT name,enabled FROM desks_v3 WHERE session_id=? AND id=?', (sid, did)).fetchone()
        if not row:
            raise HTTPException(404, 'Desk not found')
        return row

    def render(sid, did, row, now):
        counts = {'waiting': 0, 'called': 0, 'in_service': 0}
        for status, count in db.execute('''SELECT t.status,COUNT(*) FROM assignments_v3 a
            JOIN tickets_v2 t ON t.ticket=a.ticket AND t.session_id=a.session_id
            WHERE a.session_id=? AND a.desk_id=? AND t.expires>? GROUP BY t.status''', (sid, did, now)):
            if status in counts:
                counts[status] = count
        return {'id': did, 'name': cipher.decrypt(row[0]).decode(), 'enabled': bool(row[1]), 'counts': counts}

    @app.get('/api/sessions/{sid}/desks')
    @synchronized
    def list_desks(sid: str, x_host_token: str = Header(None)):
        host(x_host_token)
        with transaction():
            now = clock()
            check_session(sid, now)
            rows = db.execute('SELECT id,name,enabled FROM desks_v3 WHERE session_id=? ORDER BY rowid', (sid,)).fetchall()
            return [render(sid, row[0], row[1:], now) for row in rows]

    @app.post('/api/sessions/{sid}/desks')
    @synchronized
    def create_desk(sid: str, data: DeskCreate, x_host_token: str = Header(None)):
        host(x_host_token)
        with transaction():
            now = clock()
            check_session(sid, now)
            name = valid_name(data.name)
            did = secrets.token_urlsafe(18)
            db.execute('INSERT INTO desks_v3 (session_id,id,name,enabled) VALUES (?,?,?,1)', (sid, did, cipher.encrypt(name.encode())))
            return render(sid, did, desk(sid, did), now)

    @app.patch('/api/sessions/{sid}/desks/{did}')
    @synchronized
    def update_desk(sid: str, did: str, data: DeskPatch, x_host_token: str = Header(None)):
        host(x_host_token)
        with transaction():
            now = clock()
            check_session(sid, now)
            row = desk(sid, did)
            fields = data.model_fields_set
            if not fields or ('name' in fields and data.name is None) or ('enabled' in fields and data.enabled is None):
                raise HTTPException(422, 'Invalid desk update')
            name = cipher.encrypt(valid_name(data.name).encode()) if 'name' in fields else row[0]
            enabled = data.enabled if 'enabled' in fields else bool(row[1])
            if not enabled and db.execute('''SELECT 1 FROM assignments_v3 a JOIN tickets_v2 t
                ON t.ticket=a.ticket AND t.session_id=a.session_id WHERE a.session_id=? AND a.desk_id=?
                AND t.expires>? AND t.status IN ('waiting','called','in_service') LIMIT 1''', (sid, did, now)).fetchone():
                raise HTTPException(409, 'Desk has active assignments')
            db.execute('UPDATE desks_v3 SET name=?,enabled=? WHERE session_id=? AND id=?', (name, int(enabled), sid, did))
            return render(sid, did, desk(sid, did), now)

    @app.post('/api/sessions/{sid}/registrations/{ticket}/assignment')
    @synchronized
    def assign(sid: str, ticket: str, data: Assignment, x_host_token: str = Header(None)):
        host(x_host_token)
        with transaction():
            now = clock()
            check_session(sid, now)
            if data.desk_id is not None and not desk(sid, data.desk_id)[1]:
                raise HTTPException(409, 'Desk is disabled')
            row = db.execute('SELECT status FROM tickets_v2 WHERE session_id=? AND ticket=? AND expires>?', (sid, ticket, now)).fetchone()
            if not row:
                raise HTTPException(404, 'Ticket not found')
            if row[0] not in ('waiting', 'called', 'in_service'):
                raise HTTPException(409, 'Ticket is not active')
            if not -(2**63) <= data.priority < 2**63:
                raise HTTPException(422, 'Invalid priority')
            previous = db.execute('SELECT desk_id FROM assignments_v3 WHERE ticket=? AND session_id=?', (ticket, sid)).fetchone()
            if data.desk_id is None:
                db.execute('DELETE FROM assignments_v3 WHERE ticket=? AND session_id=?', (ticket, sid))
                if previous:
                    db.execute("UPDATE tickets_v2 SET status='waiting' WHERE session_id=? AND ticket=?", (sid, ticket))
                return {'ticket': ticket, 'desk_id': None, 'priority': None, 'status': 'waiting' if previous else row[0]}
            db.execute('INSERT INTO assignments_v3(ticket,session_id,desk_id,priority) VALUES(?,?,?,?) ON CONFLICT(ticket) DO UPDATE SET session_id=excluded.session_id,desk_id=excluded.desk_id,priority=excluded.priority', (ticket, sid, data.desk_id, data.priority))
            if not previous or previous[0] != data.desk_id:
                db.execute("UPDATE tickets_v2 SET status='waiting' WHERE session_id=? AND ticket=?", (sid, ticket))
                status = 'waiting'
            else:
                status = row[0]
            return {'ticket': ticket, 'desk_id': data.desk_id, 'priority': data.priority, 'status': status}

    @app.post('/api/sessions/{sid}/desks/{did}/call-next')
    @synchronized
    def call_next(sid: str, did: str, x_host_token: str = Header(None)):
        host(x_host_token)
        with transaction():
            now = clock()
            check_session(sid, now)
            if not desk(sid, did)[1]:
                raise HTTPException(409, 'Desk is disabled')
            base = '''FROM assignments_v3 a JOIN tickets_v2 t ON t.ticket=a.ticket AND t.session_id=a.session_id WHERE a.session_id=? AND a.desk_id=? AND t.expires>?'''
            if db.execute('SELECT 1 ' + base + " AND t.status IN ('called','in_service') LIMIT 1", (sid, did, now)).fetchone():
                raise HTTPException(409, 'Desk is occupied')
            row = db.execute('SELECT t.ticket ' + base + " AND t.status='waiting' ORDER BY a.priority DESC,t.seq ASC LIMIT 1", (sid, did, now)).fetchone()
            if not row:
                raise HTTPException(409, 'No waiting tickets')
            db.execute("UPDATE tickets_v2 SET status='called' WHERE session_id=? AND ticket=?", (sid, row[0]))
            return {'ticket': row[0], 'desk_id': did, 'status': 'called'}
