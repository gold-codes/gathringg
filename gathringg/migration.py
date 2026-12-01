"""Offline, operator-controlled legacy database cutover; never runs at startup."""
import argparse
import base64
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


def _verify_backup(source, backup):
    """Compare the locked source with its backup, including hidden rowids."""
    if source.execute('PRAGMA user_version').fetchone() != backup.execute('PRAGMA user_version').fetchone():
        raise ValueError('Backup user_version differs from source')
    if list(source.iterdump()) != list(backup.iterdump()):
        raise ValueError('Backup differs from source')
    tables = source.execute("PRAGMA main.table_list").fetchall()
    if not tables:
        raise ValueError('Cannot verify backup rowids: SQLite table_list unavailable')
    for _, name, kind, _, without_rowid, _ in tables:
        if kind != 'table' or name.startswith('sqlite_') or without_rowid:
            continue
        quoted = '"' + name.replace('"', '""') + '"'
        columns = {r[1].lower() for r in source.execute(f'PRAGMA table_info({quoted})')}
        alias = next((n for n in ('rowid', '_rowid_', 'oid') if n not in columns), None)
        if alias is None:
            raise ValueError('Cannot verify backup rowids for ' + name)
        query = f'SELECT {alias}, * FROM {quoted} ORDER BY {alias}'
        if list(source.execute(query)) != list(backup.execute(query)):
            raise ValueError('Backup rowids or data differ from source')


def _abort_locked_backup(status, remaining, total):
    if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        raise sqlite3.OperationalError('Database locked during backup')


def migrate(database, backup, passphrase, *, ownership_confirmed=False):
    if ownership_confirmed is not True:
        raise ValueError('Exclusive application ownership must be explicitly confirmed')
    source, target = Path(database).resolve(), Path(backup).resolve()
    if source == target or not source.is_file():
        raise ValueError('Source must exist and differ from backup')
    # Never overwrite an existing backup; create it exclusively.
    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        db = sqlite3.connect(source.as_uri() + '?mode=rw', uri=True, timeout=0)
        try:
            db.execute('BEGIN EXCLUSIVE')
            db.rollback()
            with sqlite3.connect(target, timeout=0) as copy:
                deadline = time.monotonic() + 30
                def progress(status, remaining, total):
                    _abort_locked_backup(status, remaining, total)
                    if time.monotonic() > deadline:
                        raise TimeoutError('Database backup exceeded 30 seconds; retry offline')
                db.backup(copy, pages=128, progress=progress, sleep=0.01)
                if copy.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                    raise ValueError('Backup integrity check failed')
            db.execute('BEGIN EXCLUSIVE')
            try:
                # Ensure the backup corresponds to the locked source, not a stale snapshot.
                with sqlite3.connect(target) as copy:
                    _verify_backup(db, copy)
                names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
                if names != {'meta', 'registrations'}:
                    raise ValueError('Not an unmigrated legacy database')
                salt = db.execute("SELECT value FROM meta WHERE key='salt'").fetchone()
                check = db.execute("SELECT value FROM meta WHERE key='check'").fetchone()
                if not salt or not check:
                    raise ValueError('Missing legacy encryption metadata')
                cipher = Fernet(base64.urlsafe_b64encode(Scrypt(salt=salt[0], length=32, n=2**14, r=8, p=1).derive(passphrase.encode())))
                try:
                    if cipher.decrypt(check[0]) != b'gathringg':
                        raise ValueError('Invalid key check')
                    row = db.execute("SELECT value FROM meta WHERE key='session'").fetchone()
                    registrations = db.execute('SELECT ticket,created,expires,status,payload FROM registrations ORDER BY rowid').fetchall()
                    if registrations and not row:
                        raise ValueError('Orphaned legacy tickets')
                    session = json.loads(cipher.decrypt(row[0])) if row else None
                    for registration in registrations:
                        json.loads(cipher.decrypt(registration[4]))
                except Exception as exc:
                    raise ValueError('Invalid passphrase or corrupt legacy data') from exc
                db.execute('CREATE TABLE sessions_v2 (id TEXT PRIMARY KEY, expires REAL NOT NULL, payload BLOB NOT NULL)')
                db.execute('CREATE TABLE tickets_v2 (seq INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, ticket TEXT NOT NULL UNIQUE, created REAL NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL, payload BLOB NOT NULL)')
                db.execute('CREATE INDEX tickets_v2_session ON tickets_v2(session_id, seq)')
                if session is not None:
                    session_id = session.get('id')
                    payload = row[0]
                    if 'id' not in session:
                        session_id = secrets.token_urlsafe(24)
                        session['id'] = session_id
                        payload = cipher.encrypt(json.dumps(session).encode())
                    if not isinstance(session_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{32}', session_id, re.ASCII):
                        raise ValueError('Invalid or non-routable session ID; migration aborted')
                    db.execute('INSERT INTO sessions_v2 VALUES (?,?,?)', (session_id, session['expires'], payload))
                    db.executemany('INSERT INTO tickets_v2 (session_id,ticket,created,expires,status,payload) VALUES (?,?,?,?,?,?)', [(session_id, *r) for r in registrations])
                    db.execute("DELETE FROM meta WHERE key='session'")
                    db.execute('DELETE FROM registrations')
                db.execute('CREATE TABLE gathringg_schema (version INTEGER NOT NULL)')
                db.execute('INSERT INTO gathringg_schema VALUES (2)')
                db.commit()
            except BaseException:
                db.rollback()
                raise
        finally:
            db.close()
    except BaseException:
        # Keep the backup for inspection/recovery even on failure.
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database')
    parser.add_argument('backup', help='new backup file; must not exist')
    parser.add_argument('--confirm-exclusive-ownership', action='store_true', help='all old and new app processes are stopped and will remain stopped')
    args = parser.parse_args()
    if not args.confirm_exclusive_ownership:
        parser.error('explicit --confirm-exclusive-ownership is required')
    migrate(args.database, args.backup, getpass.getpass('Database passphrase: '), ownership_confirmed=True)
    print('Migration complete. Keep the backup until the migrated data is verified.')


if __name__ == '__main__':
    main()
