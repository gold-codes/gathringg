"""Offline regression for the previous server's unknown-answer rejection."""
import importlib.util
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.error import HTTPError

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient


def test_legacy_unknown_field_guard_rejects_probe_marker(capsys):
    spec = importlib.util.spec_from_file_location(
        'legacy_probe', Path(__file__).resolve().parents[1] / 'tools' / 'pi_visitor_test.py'
    )
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    session = {'id': 'abcdefghijklmnop', 'name': 'fictional test', 'created': 123,
               'accepting': True,
               'fields': [{'id': 'name', 'type': 'text', 'required': True}]}
    registrations = []
    app = FastAPI()

    @app.get('/api/session')
    def get_session():
        # Simulate a server exposing an identity but retaining legacy registration.
        return session

    @app.post('/api/register')
    def register(data: dict):
        answers = data['answers']
        # Exact unknown-field guard from the previous app.py validate_answers.
        if set(answers) - {f['id'] for f in session['fields']}:
            raise HTTPException(422, 'Unknown field')
        registrations.append(answers)
        return {'ticket': 'abcdefghijkl'}

    client = TestClient(app)
    assert client.post('/api/register', json={'answers': {'name': 'Control'}}).status_code == 200
    registrations.clear()
    statuses = []

    def request(_opener, url, data=None):
        if data is None:
            return client.get('/api/session').json()
        response = client.post('/api/register', json=data)
        statuses.append(response.status_code)
        if response.status_code != 200:
            raise HTTPError(url, response.status_code, 'rejected', {}, None)
        return response.json()

    argv = ['probe', 'https://example.invalid', '--start-at', '150',
            '--session-name', 'fictional test', '--session-created', '123']
    with patch.object(sys, 'argv', argv), patch.object(probe.time, 'time', return_value=100), \
         patch.object(probe.time, 'sleep'), patch.object(probe, 'request', side_effect=request):
        assert probe.main() == 1
    assert statuses == [422]
    assert registrations == []
    output = capsys.readouterr()
    assert 'PASS' not in output.out
    assert 'FAIL: HTTP status 422' in output.err
