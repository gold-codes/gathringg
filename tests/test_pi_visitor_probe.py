import importlib.util
from pathlib import Path
import sys
from unittest import mock
import pytest

spec = importlib.util.spec_from_file_location('pi_visitor_test', Path(__file__).resolve().parents[1] / 'tools' / 'pi_visitor_test.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def test_wrong_named_session_never_registers(capsys):
    session = {'name': 'real session', 'created': 123.0, 'accepting': True,
               'fields': [{'id': 'name', 'type': 'text', 'required': True}]}
    argv = ['probe', 'https://example.invalid', '--start-at', '150',
            '--session-name', 'fictional test', '--session-created', '123']
    with mock.patch.object(sys, 'argv', argv), mock.patch.object(probe.time, 'time', return_value=100), \
         mock.patch.object(probe, 'request', return_value=session) as request:
        assert probe.main() == 1
    assert [call.args[1] for call in request.call_args_list] == ['https://example.invalid/api/session']
    assert 'READY' not in capsys.readouterr().out


@pytest.mark.parametrize('session', [
    None, {},
    {'name': 'fictional test', 'accepting': True, 'fields': []},
    {'name': 'fictional test', 'created': 124, 'accepting': True,
     'fields': [{'id': 'name', 'type': 'text', 'required': True}]},
    {'name': 'fictional test', 'created': 123, 'accepting': True, 'fields': [None]},
])
def test_unverifiable_session_never_registers(session):
    argv = ['probe', 'https://example.invalid', '--start-at', '150',
            '--session-name', 'fictional test', '--session-created', '123']
    with mock.patch.object(sys, 'argv', argv), mock.patch.object(probe.time, 'time', return_value=100), \
         mock.patch.object(probe, 'request', return_value=session) as request:
        assert probe.main() == 1
    assert request.call_count == 1


def test_changed_session_after_wait_never_registers():
    session = {'id': 'abcdefghijklmnop', 'name': 'fictional test', 'created': 123, 'accepting': True,
               'fields': [{'id': 'name', 'type': 'text', 'required': True}]}
    argv = ['probe', 'https://example.invalid', '--start-at', '150',
            '--session-name', 'fictional test', '--session-created', '123']
    with mock.patch.object(sys, 'argv', argv), mock.patch.object(probe.time, 'time', return_value=100), \
         mock.patch.object(probe.time, 'sleep'), \
         mock.patch.object(probe, 'request', side_effect=[session, {**session, 'created': 124}]) as request:
        assert probe.main() == 1
    assert request.call_count == 2


def test_legacy_session_without_identity_never_registers():
    session = {'name': 'fictional test', 'created': 123, 'accepting': True,
               'fields': [{'id': 'name', 'type': 'text', 'required': True}]}
    argv = ['probe', 'https://example.invalid', '--start-at', '150',
            '--session-name', 'fictional test', '--session-created', '123']
    with mock.patch.object(sys, 'argv', argv), mock.patch.object(probe.time, 'time', return_value=100), \
         mock.patch.object(probe, 'request', return_value=session) as request:
        assert probe.main() == 1
    assert request.call_count == 1


def test_matching_session_completes_probe():
    session = {'id': 'abcdefghijklmnop', 'name': 'fictional test', 'created': 123, 'accepting': True,
               'fields': [{'id': 'name', 'type': 'text', 'required': True}]}
    argv = ['probe', 'https://example.invalid', '--start-at', '150',
            '--session-name', 'fictional test', '--session-created', '123']
    responses = [session, session, {'ticket': 'abcdefghijkl'},
                 {'status': 'waiting', 'position': 1}, {'status': 'called'}]
    with mock.patch.object(sys, 'argv', argv), mock.patch.object(probe.time, 'time', return_value=100), \
         mock.patch.object(probe.time, 'sleep'), \
         mock.patch.object(probe, 'request', side_effect=responses) as request:
        assert probe.main() == 0
    assert request.call_args_list[2].args[1:] == (
        'https://example.invalid/api/register', {'answers': {'name': 'Fictional Visitor',
         '__gathringg_session_precondition__': {'name': 'fictional test', 'created': 123, 'id': 'abcdefghijklmnop'}}})


def test_missing_identity_fails_before_request():
    argv = ['probe', 'https://example.invalid', '--start-at', '150']
    with mock.patch.object(sys, 'argv', argv), mock.patch.object(probe, 'request') as request:
        with pytest.raises(SystemExit) as exc:
            probe.main()
    assert exc.value.code == 2
    request.assert_not_called()
