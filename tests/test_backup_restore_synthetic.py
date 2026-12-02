"""Offline SQLite backup/cutover regressions using only synthetic data."""
import json
import sqlite3
import subprocess
import sys
import threading

import pytest
from fastapi.testclient import TestClient

from gathringg.app import create_app
from gathringg.migration import migrate_v2_to_v3

PASS = 'synthetic-only-passphrase'


def make_data(path):
    app = create_app(path, PASS, clock=lambda: 1000.0)
    client = TestClient(app)
    headers = {'x-host-token': client.post('/api/host/login', json={'password': PASS}).json()['token']}
    data = []
    for name, hours in [('Synthetic Short', 24), ('Synthetic Long', 48)]:
        response = client.post('/api/sessions', headers=headers, json={
            'name': name, 'template': 'general', 'database_hours': hours, 'record_hours': 24})
        assert response.status_code == 200, response.text
        sid = response.json()['id']
        ticket = client.post(f'/api/sessions/{sid}/register', json={'answers': {'name': name + ' Visitor'}}).json()['ticket']
        desk = client.post(f'/api/sessions/{sid}/desks', headers=headers, json={'name': name + ' Desk'}).json()['id']
        assert client.post(f'/api/sessions/{sid}/registrations/{ticket}/assignment', headers=headers,
                           json={'desk_id': desk, 'priority': 7}).status_code == 200
        data.append((sid, ticket, desk, name))
    app.state.db.close()
    return data


def copy_db(source, target):
    with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
        src.backup(dst)


def downgrade(path):
    with sqlite3.connect(path) as db:
        db.execute('DROP TABLE assignments_v3')
        db.execute('DROP TABLE desks_v3')
        db.execute('UPDATE gathringg_schema SET version=2')


def test_v2_migrate_and_restore_real_encrypted_values(tmp_path):
    source, backup, restored = (tmp_path / n for n in ('source.db', 'backup.db', 'restored.db'))
    records = make_data(source)
    downgrade(source)
    with sqlite3.connect(source) as db:
        before_sessions = db.execute('SELECT * FROM sessions_v2 ORDER BY id').fetchall()
        before_tickets = db.execute('SELECT * FROM tickets_v2 ORDER BY seq').fetchall()
        assert b'Synthetic' not in b''.join(row[-1] for row in before_sessions + before_tickets)
    migrate_v2_to_v3(source, backup, PASS, ownership_confirmed=True)
    copy_db(backup, restored)
    for path, version in [(source, 3), (restored, 2)]:
        with sqlite3.connect(path) as db:
            assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
            assert db.execute('SELECT version FROM gathringg_schema').fetchone() == (version,)
            assert db.execute('SELECT * FROM sessions_v2 ORDER BY id').fetchall() == before_sessions
            assert db.execute('SELECT * FROM tickets_v2 ORDER BY seq').fetchall() == before_tickets
        app = create_app(path, PASS, clock=lambda: 1001.0)
        client = TestClient(app)
        headers = {'x-host-token': client.post('/api/host/login', json={'password': PASS}).json()['token']}
        for sid, ticket, _, name in records:
            assert client.get(f'/api/sessions/{sid}').json()['name'] == name
            row = client.get(f'/api/sessions/{sid}/registrations', headers=headers).json()[0]
            assert row['ticket'] == ticket and row['answers'] == {'name': name + ' Visitor'}
        app.state.db.close()


def test_v3_restore_isolation_and_actual_expiry_deletion(tmp_path):
    source, backup, restored = (tmp_path / n for n in ('source.db', 'backup.db', 'restored.db'))
    records = make_data(source)
    copy_db(source, backup)
    copy_db(backup, restored)
    app = create_app(restored, PASS, clock=lambda: 1001.0)
    client = TestClient(app)
    headers = {'x-host-token': client.post('/api/host/login', json={'password': PASS}).json()['token']}
    for sid, ticket, desk, name in records:
        row = client.get(f'/api/sessions/{sid}/registrations', headers=headers).json()[0]
        assert (row['ticket'], row['desk_id'], row['priority'], row['desk_name']) == (ticket, desk, 7, name + ' Desk')
    a, b = records
    assert client.post(f'/api/sessions/{b[0]}/registrations/{a[1]}/assignment', headers=headers,
                       json={'desk_id': b[2], 'priority': 0}).status_code == 404
    assert client.post(f'/api/sessions/{a[0]}/registrations/{a[1]}/assignment', headers=headers,
                       json={'desk_id': b[2], 'priority': 0}).status_code == 404
    app.state.db.close()
    # At the first session deadline its session and ticket expire; the other
    # session survives, but its independently expiring ticket does not.
    app = create_app(restored, PASS, clock=lambda: 1000.0 + 24 * 3600)
    client = TestClient(app)
    assert client.get(f'/api/sessions/{a[0]}').status_code == 404
    assert client.get(f'/api/sessions/{b[0]}').status_code == 200
    for _, ticket, _, _ in records:
        assert client.get(f'/api/ticket/{ticket}').status_code == 404
    for table in ('tickets_v2', 'assignments_v3'):
        assert app.state.db.execute(f'SELECT count(*) FROM {table}').fetchone() == (0,)
    assert app.state.db.execute('SELECT session_id FROM desks_v3').fetchall() == [(b[0],)]
    assert app.state.db.execute('SELECT id FROM sessions_v2').fetchall() == [(b[0],)]
    app.state.db.close()


def test_v2_interrupted_upgrade_rolls_back_and_backup_restores(tmp_path):
    source, backup, restored = (tmp_path / n for n in ('source.db', 'backup.db', 'restored.db'))
    make_data(source)
    downgrade(source)
    with sqlite3.connect(source) as db:
        db.execute("CREATE TRIGGER interrupt_upgrade BEFORE UPDATE ON gathringg_schema BEGIN SELECT RAISE(ABORT, 'interrupted'); END")
        before = list(db.iterdump())
    with pytest.raises(sqlite3.IntegrityError, match='interrupted'):
        migrate_v2_to_v3(source, backup, PASS, ownership_confirmed=True)
    copy_db(backup, restored)
    for path in (source, restored):
        with sqlite3.connect(path) as db:
            assert list(db.iterdump()) == before
            assert db.execute('SELECT version FROM gathringg_schema').fetchone() == (2,)
            assert db.execute("SELECT name FROM sqlite_master WHERE name IN ('desks_v3','assignments_v3')").fetchall() == []


def test_v2_process_killed_mid_transaction_recovers(tmp_path):
    source, backup, restored = (tmp_path / n for n in ('source.db', 'backup.db', 'restored.db'))
    make_data(source)
    downgrade(source)
    with sqlite3.connect(source) as db:
        assert db.execute('PRAGMA journal_mode=DELETE').fetchone() == ('delete',)
        before = list(db.iterdump())
    script = '''
import json, os, sys, time
sys.path[:0] = json.loads(sys.argv[4])
import gathringg.migration as m
original = m.create_v3_tables
def pause(db):
    original(db)
    print(f'transaction-open {os.getpid()}', flush=True)
    time.sleep(60)
m.create_v3_tables = pause
m.migrate_v2_to_v3(sys.argv[1], sys.argv[2], sys.argv[3], ownership_confirmed=True)
'''
    # The Windows venv launcher spawns another process; kill the actual interpreter.
    child = subprocess.Popen([sys._base_executable, '-c', script, str(source), str(backup), PASS,
                              json.dumps(sys.path)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    line = []
    reader = threading.Thread(target=lambda: line.append(child.stdout.readline()), daemon=True)
    reader.start()
    try:
        reader.join(20)
        assert line == [f'transaction-open {child.pid}\n'], 'child failed to reach uncommitted migration'
        journal = source.with_name(source.name + '-journal')
        assert journal.exists() and journal.stat().st_size > 0
    finally:
        child.kill()
        child.communicate(timeout=10)
        reader.join(10)
    assert child.returncode != 0
    copy_db(backup, restored)
    for path in (source, restored):
        with sqlite3.connect(path) as db:
            assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
            assert list(db.iterdump()) == before
            assert db.execute('SELECT version FROM gathringg_schema').fetchone() == (2,)


@pytest.mark.parametrize('damage', [b'not a SQLite database', b'SQLite format 3\x00'])
def test_physically_corrupt_backup_rejected(tmp_path, monkeypatch, damage):
    import gathringg.migration as migration
    source, backup = tmp_path / 'source.db', tmp_path / 'backup.db'
    make_data(source)
    downgrade(source)
    with sqlite3.connect(source) as db:
        before = list(db.iterdump())
    verify = migration._verify_backup
    def corrupt_then_verify(db, copy):
        copy.close()
        backup.write_bytes(damage)
        with sqlite3.connect(backup) as damaged:
            verify(db, damaged)
    monkeypatch.setattr(migration, '_verify_backup', corrupt_then_verify)
    with pytest.raises(sqlite3.DatabaseError):
        migrate_v2_to_v3(source, backup, PASS, ownership_confirmed=True)
    assert backup.read_bytes() == damage
    with sqlite3.connect(source) as db:
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert list(db.iterdump()) == before
        assert db.execute('SELECT version FROM gathringg_schema').fetchone() == (2,)


def test_v2_wrong_passphrase_preserves_restorable_backup(tmp_path):
    source, backup, restored = (tmp_path / n for n in ('source.db', 'backup.db', 'restored.db'))
    records = make_data(source)
    downgrade(source)
    with sqlite3.connect(source) as db:
        before = list(db.iterdump())
    with pytest.raises(ValueError, match='passphrase'):
        migrate_v2_to_v3(source, backup, 'wrong', ownership_confirmed=True)
    copy_db(backup, restored)
    for path in (source, restored):
        with sqlite3.connect(path) as db:
            assert list(db.iterdump()) == before
        app = create_app(path, PASS, clock=lambda: 1001.0)
        assert TestClient(app).get(f'/api/sessions/{records[0][0]}').json()['name'] == records[0][3]
        app.state.db.close()


def test_damaged_backup_is_rejected_before_cutover(tmp_path, monkeypatch):
    import gathringg.migration as migration
    source, backup = tmp_path / 'source.db', tmp_path / 'backup.db'
    make_data(source)
    downgrade(source)
    with sqlite3.connect(source) as db:
        before = list(db.iterdump())
    verify = migration._verify_backup
    def damage_then_verify(db, copy):
        copy.execute("UPDATE meta SET value=? WHERE key='check'", (b'damaged ciphertext',))
        copy.commit()
        verify(db, copy)
    monkeypatch.setattr(migration, '_verify_backup', damage_then_verify)
    with pytest.raises(ValueError, match='Backup'):
        migrate_v2_to_v3(source, backup, PASS, ownership_confirmed=True)
    with sqlite3.connect(source) as db:
        assert list(db.iterdump()) == before
        assert db.execute('SELECT version FROM gathringg_schema').fetchone() == (2,)
