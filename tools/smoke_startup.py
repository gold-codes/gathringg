"""Start the actual CLI with disposable state and probe both loopback listeners."""
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener

LOG_LIMIT = 16384
BODY_LIMIT = 262144
PASSPHRASE = b'disposable-smoke-passphrase'


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def check_identity(response, marker, name):
    body = response.read(BODY_LIMIT + 1)
    if len(body) > BODY_LIMIT or marker not in body:
        raise RuntimeError(f'{name} listener identity mismatch or response too large')


@contextmanager
def disposable_directory():
    directory = tempfile.TemporaryDirectory()
    try:
        yield directory.name
    finally:
        # Windows can briefly retain a handle after child process termination.
        # Never ignore a persistent failure or delete outside this owned directory.
        for attempt in range(5):
            try:
                directory.cleanup()
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.2)


def main():
    host_port = free_port()
    visitor_port = free_port()
    while visitor_port == host_port:
        visitor_port = free_port()
    opener = build_opener(ProxyHandler({}))
    log = bytearray()
    lock = threading.Lock()
    stage = 'child startup'
    with disposable_directory() as directory:
        process = subprocess.Popen(
            [sys.executable, '-c',
             "import getpass, runpy; getpass.getpass = lambda prompt: input(prompt); "
             "runpy.run_module('gathringg', run_name='__main__')",
             '--database', str(Path(directory) / 'smoke.sqlite'),
             '--port', str(host_port), '--visitor-port', str(visitor_port)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )

        def drain():
            while True:
                chunk = process.stdout.read1(4096)
                if not chunk:
                    break
                with lock:
                    log.extend(chunk)
                    del log[:-LOG_LIMIT]

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()

        def check_health():
            if process.poll() is not None:
                raise RuntimeError(f'application exited early: {process.returncode}')

        try:
            process.stdin.write(PASSPHRASE + b'\n')
            process.stdin.close()
            for port, name, marker in (
                (host_port, 'host', b'<title>Gathringg</title>'),
                (visitor_port, 'visitor', b'<title>Gathringg visitor</title>'),
            ):
                stage = name + ' listener startup'
                deadline = time.monotonic() + 30
                while True:
                    check_health()
                    try:
                        with opener.open(f'http://127.0.0.1:{port}/', timeout=1) as response:
                            if response.status != 200:
                                raise RuntimeError(f'{name} listener returned {response.status}')
                            check_identity(response, marker, name)
                        check_health()
                        break
                    except (URLError, TimeoutError):
                        if time.monotonic() >= deadline:
                            raise RuntimeError(f'{name} listener did not start') from None
                        time.sleep(0.1)
            stage = 'visitor access check'
            try:
                with opener.open(f'http://127.0.0.1:{visitor_port}/api/host/login', data=b'{}', timeout=2):
                    raise RuntimeError('visitor listener exposed host login')
            except HTTPError as exc:
                if exc.code != 404:
                    raise RuntimeError(f'visitor host login returned {exc.code}, expected 404') from exc
            # A bind failure can terminate the child just after another process answers.
            time.sleep(0.5)
            check_health()
            with lock:
                output = bytes(log)
            for port in (host_port, visitor_port):
                if f'Uvicorn running on http://127.0.0.1:{port} '.encode() not in output:
                    raise RuntimeError(f'child did not report starting listener on port {port}')
            check_health()
        finally:
            failed = sys.exc_info()[0] is not None
            if not process.stdin.closed:
                try:
                    process.stdin.close()
                except BrokenPipeError:
                    pass
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            reader.join(timeout=5)
            process.stdout.close()
            if failed:
                print(f'CLI startup failed: {stage}', file=sys.stderr)
    print('CLI startup: host and visitor identities verified; visitor host login 404')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        # Exceptions can contain paths, credentials, or arbitrary child output.
        print('CLI startup failed; details suppressed', file=sys.stderr)
        sys.exit(1)
