import sqlite3

import pytest


def test_backup_verification_rejects_changed_rowid(tmp_path):
    from gathringg.migration import _verify_backup

    source = sqlite3.connect(tmp_path / 'source.db')
    backup = sqlite3.connect(tmp_path / 'backup.db')
    try:
        source.execute('CREATE TABLE registrations (ticket TEXT PRIMARY KEY, payload BLOB)')
        source.execute('INSERT INTO registrations(rowid, ticket, payload) VALUES (42, ?, ?)', ('a', b'ciphertext'))
        source.commit()
        source.backup(backup)
        backup.execute('UPDATE registrations SET rowid=43')
        backup.commit()
        assert list(source.iterdump()) == list(backup.iterdump())
        with pytest.raises(ValueError, match='backup|Backup|changed'):
            _verify_backup(source, backup)
    finally:
        source.close()
        backup.close()


def test_backup_verification_rejects_changed_user_version(tmp_path):
    from gathringg.migration import _verify_backup

    with sqlite3.connect(tmp_path / 'source.db') as source, sqlite3.connect(tmp_path / 'backup.db') as backup:
        source.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value BLOB)')
        source.execute('PRAGMA user_version=17')
        source.backup(backup)
        backup.execute('PRAGMA user_version=18')
        assert list(source.iterdump()) == list(backup.iterdump())
        with pytest.raises(ValueError, match='user_version'):
            _verify_backup(source, backup)


def test_backup_verification_rejects_changed_encrypted_metadata(tmp_path):
    from gathringg.migration import _verify_backup

    with sqlite3.connect(tmp_path / 'source.db') as source, sqlite3.connect(tmp_path / 'backup.db') as backup:
        source.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value BLOB)')
        source.execute('INSERT INTO meta VALUES (?, ?)', ('check', b'\x00cipher\xff'))
        source.commit()
        source.backup(backup)
        backup.execute('UPDATE meta SET value=?', (b'\x00cipher\xfe',))
        backup.commit()
        with pytest.raises(ValueError, match='Backup'):
            _verify_backup(source, backup)


def test_backup_lock_callback_aborts_real_locked_backup(tmp_path):
    from gathringg.migration import _abort_locked_backup

    path = tmp_path / 'source.db'
    with sqlite3.connect(path) as locker:
        locker.execute('CREATE TABLE data (value)')
        locker.execute('BEGIN EXCLUSIVE')
        with sqlite3.connect(path, timeout=0) as source, sqlite3.connect(tmp_path / 'backup.db') as backup:
            with pytest.raises(sqlite3.OperationalError, match='locked'):
                source.backup(backup, pages=1, progress=_abort_locked_backup, sleep=0.01)
