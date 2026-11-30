import io
import subprocess
import sys
from types import SimpleNamespace
from urllib.error import URLError
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('smoke_startup', Path(__file__).resolve().parents[1] / 'tools' / 'smoke_startup.py')
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


def test_generic_http_200_does_not_prove_identity():
    with pytest.raises(RuntimeError, match='identity'):
        smoke.check_identity(io.BytesIO(b'<html>hello</html>'), b'<title>Gathringg</title>', 'host')


def test_child_failure_does_not_disclose_output_and_is_reaped(monkeypatch, capsys):
    real_popen = subprocess.Popen
    children = []

    def launch_fixture(*args, **kwargs):
        child = real_popen([sys.executable, '-c',
                            "import sys; print('credential=fragment-secret C:/private/user/file', flush=True); sys.exit(7)"], **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(smoke.subprocess, 'Popen', launch_fixture)
    with pytest.raises((RuntimeError, BrokenPipeError)):
        smoke.main()
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert 'fragment-secret' not in output
    assert 'C:/private/user/file' not in output
    assert children[0].poll() is not None


def test_timeout_cleans_up_live_child_and_suppresses_exception_details(monkeypatch, capsys):
    real_popen = subprocess.Popen
    children = []

    def launch_fixture(*args, **kwargs):
        child = real_popen([sys.executable, '-c', 'import time; time.sleep(60)'], **kwargs)
        children.append(child)
        return child

    def fail_open(*args, **kwargs):
        raise URLError('credential=partial-secret /private/example')

    ticks = iter((0, 31))
    monkeypatch.setattr(smoke.subprocess, 'Popen', launch_fixture)
    monkeypatch.setattr(smoke, 'build_opener', lambda *args: SimpleNamespace(open=fail_open))
    monkeypatch.setattr(smoke, 'time', SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda _: None))
    with pytest.raises(RuntimeError, match='host listener did not start') as error:
        smoke.main()
    captured = capsys.readouterr()
    assert 'partial-secret' not in str(error.value) + captured.out + captured.err
    assert '/private/example' not in str(error.value) + captured.out + captured.err
    assert 'host listener startup' in captured.err
    assert children[0].poll() is not None


def test_transient_temporary_cleanup_permission_error_retries_before_success(monkeypatch, capsys):
    cleanup = smoke.tempfile.TemporaryDirectory.cleanup
    attempts = []

    def flaky_cleanup(directory):
        attempts.append(1)
        if len(attempts) == 1:
            raise PermissionError('private-path secret-value')
        return cleanup(directory)

    monkeypatch.setattr(smoke.tempfile.TemporaryDirectory, 'cleanup', flaky_cleanup)
    smoke.main()
    captured = capsys.readouterr()
    assert len(attempts) == 2
    assert 'identities verified' in captured.out
    assert 'private-path' not in captured.out + captured.err
    assert 'secret-value' not in captured.out + captured.err


def test_persistent_cleanup_failure_is_bounded_and_never_reports_success(monkeypatch, capsys):
    cleanup = smoke.tempfile.TemporaryDirectory.cleanup
    directories = []

    def denied(directory):
        directories.append(directory)
        raise PermissionError('private-path secret-value')

    monkeypatch.setattr(smoke.tempfile.TemporaryDirectory, 'cleanup', denied)
    try:
        with pytest.raises(PermissionError):
            smoke.main()
        captured = capsys.readouterr()
        assert len(directories) == 5
        assert (Path(directories[0].name) / 'smoke.sqlite').exists()
        assert 'identities verified' not in captured.out
        assert 'private-path' not in captured.out + captured.err
        assert 'secret-value' not in captured.out + captured.err
    finally:
        if directories:
            cleanup(directories[0])


def test_cli_suppresses_unexpected_exception_text():
    script = Path(__file__).resolve().parents[1] / 'tools' / 'smoke_startup.py'
    code = ("import runpy, socket, urllib.request; "
            "socket.socket = lambda *a, **k: (_ for _ in ()).throw("
            "RuntimeError('secret-fragment /private/path')); "
            "runpy.run_path(%r, run_name='__main__')" % str(script))
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=10)
    assert result.returncode == 1
    assert 'secret-fragment' not in result.stdout + result.stderr
    assert '/private/path' not in result.stdout + result.stderr
    assert 'details suppressed' in result.stderr
