#!/usr/bin/env python3
"""Fictional visitor probe; no third-party packages or network configuration."""

import argparse
import hashlib
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(opener, url, data=None):
    body = None if data is None else json.dumps(data).encode('utf-8')
    req = urllib.request.Request(
        url, data=body, headers={'Content-Type': 'application/json'}
    )
    with opener.open(req, timeout=8) as response:
        if response.status != 200:
            raise ValueError('unexpected HTTP status')
        return json.loads(response.read(65537))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        'base_url', help='Approved origin, e.g. https://192.168.1.1:8000'
    )
    parser.add_argument(
        '--start-at',
        type=float,
        required=True,
        help='Shared future Unix timestamp (UTC)',
    )
    parser.add_argument(
        '--timeout', type=int, default=120, help='Seconds to wait for called status'
    )
    parser.add_argument('--session-name', required=True, help='Exact designated test session name')
    parser.add_argument('--session-created', required=True, type=float, help='Exact designated session creation timestamp')
    parser.add_argument(
        '--allow-insecure-http',
        action='store_true',
        help='Fictional data on an explicitly approved isolated test network only',
    )
    args = parser.parse_args()
    if not args.session_name.strip() or not math.isfinite(args.session_created):
        parser.error('a nonempty session name and finite creation timestamp are required')
    parsed = urllib.parse.urlsplit(args.base_url)
    if (
        parsed.scheme not in ('http', 'https')
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path not in ('', '/')
        or parsed.query
        or parsed.fragment
    ):
        parser.error(
            'base_url must be an HTTP(S) origin without credentials, path, query or fragment'
        )
    if parsed.scheme == 'http' and not args.allow_insecure_http:
        parser.error('HTTP requires explicit --allow-insecure-http')
    if not 1 <= args.timeout <= 600 or not 0 < args.start_at - time.time() <= 300:
        parser.error(
            'start-at must be in the next 300 seconds and timeout between 1 and 600'
        )
    base = args.base_url.rstrip('/')
    # Avoid proxy environment variables sending bearer tickets off the test network.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        session = request(opener, base + '/api/session')
        fields = (
            session.get('fields')
            if isinstance(session, dict) and session.get('accepting')
            else None
        )
        if (
            not isinstance(session, dict)
            or session.get('name') != args.session_name
            or not isinstance(session.get('id'), str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{16,128}', session['id'])
            or type(session.get('created')) not in (int, float)
            or session['created'] != args.session_created
            or session.get('accepting') is not True
            or not isinstance(fields, list)
            or len(fields) != 1
            or not isinstance(fields[0], dict)
            or fields[0].get('id') != 'name'
            or fields[0].get('type') != 'text'
            or fields[0].get('required') is not True
        ):
            raise ValueError(
                'expected dedicated fictional session with one required text field named name'
            )
        print('READY: dedicated fictional session; awaiting shared start', flush=True)
        delay = args.start_at - time.time()
        if delay <= 0:
            raise ValueError(
                'shared start passed during preflight; reschedule both clients'
            )
        time.sleep(delay)
        current = request(opener, base + '/api/session')
        if current != session:
            raise ValueError('session changed during preflight')
        result = request(
            opener, base + '/api/register', {'answers': {
                'name': 'Fictional Visitor',
                '__gathringg_session_precondition__': {
                    'name': args.session_name, 'created': args.session_created,
                    'id': session['id'],
                },
            }}
        )
        ticket = result.get('ticket')
        if not isinstance(ticket, str) or not re.fullmatch(
            r'[A-Za-z0-9_-]{12,128}', ticket
        ):
            raise ValueError('invalid ticket response')
        # Fingerprint permits distinctness comparison without disclosing bearer URLs.
        print(
            'TICKET_SHA256:',
            hashlib.sha256(ticket.encode('ascii')).hexdigest(),
            flush=True,
        )
        url = base + '/api/ticket/' + urllib.parse.quote(ticket, safe='')
        first = request(opener, url)
        if (
            first.get('status') != 'waiting'
            or not isinstance(first.get('position'), int)
            or isinstance(first.get('position'), bool)
            or first['position'] < 1
        ):
            raise ValueError('initial waiting status or queue position not observed')
        print('WAITING: queue position observed', flush=True)
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            state = request(opener, url)
            if state.get('status') == 'called':
                print('PASS: called status observed', flush=True)
                return 0
            time.sleep(min(2, max(0, deadline - time.monotonic())))
        print('FAIL: called status not observed before deadline', file=sys.stderr)
    except urllib.error.HTTPError as exc:
        print('FAIL: HTTP status', exc.code, file=sys.stderr)
    except (
        urllib.error.URLError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        json.JSONDecodeError,
    ):
        print('FAIL: request or response validation failed', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
