# Gathringg

A local front desk prototype for registration and queue management. This is an initial implementation, not production-ready and not suitable for real patient or other sensitive records.

## Setup and run

The reproducible development setup targets CPython 3.14 and Node.js 24. It was tested on Windows with Python 3.14.9 and Node 24.19.0. A Linux workflow has been drafted but is not published in this repository and has not been run. Other versions are not verified. Node is only needed for the JavaScript tests. No npm packages are required.

From the project directory on Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-lock.txt
.venv\Scripts\python -m gathringg
```

On Linux or macOS, use `python3.14 -m venv .venv` and `.venv/bin/python` instead of `.venv\Scripts\python`. The lock includes development dependencies and pins transitive versions for Python 3.14; it is not a hash-verified lock. `requirements.txt` and `requirements-dev.txt` declare the version ranges. To refresh the lock after editing them, install uv and run `uv pip compile requirements-dev.txt --universal --python-version 3.14 --output-file requirements-lock.txt`, then rerun both test suites and the startup check.

Enter a strong passphrase at the prompt. Open http://localhost:8000 for the host interface and http://localhost:8001 for the separate visitor interface. By default both listeners are loopback-only. The visitor interface shares session state but does not expose host login or administration routes. The host interface also retains its visitor tab.

The passphrase is not saved; the same one is needed on restart. Losing it makes existing encrypted data inaccessible. Use `--database PATH` to change the database file, `--port NUMBER` to change the host port, and `--visitor-port NUMBER` to change the visitor port. Ports must be distinct and between 1 and 65535. Dependencies must be installed beforehand; no internet is needed to run the application afterward. No CDN is used.

For development tests and a disposable loopback startup check:

```powershell
.venv\Scripts\python -m pip check
.venv\Scripts\python -m pytest -q
node --test tests/*.test.js
.venv\Scripts\python tools/smoke_startup.py
```

Use `.venv/bin/python` on Linux or macOS. The smoke check runs the CLI entry point with a temporary database and fictional passphrase, probes both loopback listeners, and stops it. It substitutes stdin for the interactive passphrase prompt, so it does not test terminal password entry. By default, pytest collects application tests from `tests/` only; run private experiments separately by specifying their paths.

## Current features

Create and select multiple sessions, each with its own visitor link and isolated registration queue. Choose one of six starting templates, edit and reorder form fields, select retention, register visitors, display opaque tickets and QR codes, and manage waiting/called/completed queue statuses. The templates provide editable starter fields, not specialised workflows. Each session can be paused or ended. Ticket QR codes contain a URL and random bearer token, not form answers. Ticket holders can check status and queue position. The visible ticket page and host dashboard poll for updates every five seconds; dashboard polling pauses while a queue control has focus. Manual refresh is also available.

Existing single-session databases continue in legacy mode until an optional offline migration. See [MIGRATION.md](MIGRATION.md) for the required exclusive-ownership, backup, cutover and rollback precautions.

Database lifetime applies to the session and all its records; record lifetime starts at registration. The earlier expiry wins. Original timestamps are retained until deletion. Expired records are removed at startup, before requests, and approximately every minute while the server runs. The SQLite file and key-check metadata remain after session expiry; this is logical data expiry, not destruction of the database file. Operating-system time changes affect expiry.

## Privacy and limitations

Form answers and session configuration are encrypted with Fernet using a key derived from the supplied passphrase and a random salt via scrypt. The key is not saved in the database. Ticket identifiers, record timestamps, status, and the salt are not encrypted. SQLite secure deletion is enabled, but this does not guarantee removal from backups, filesystem snapshots, storage wear-leveling, swap, or earlier copies. No automatic backup deletion is provided. Protect the device, passphrase, and backups; use full-disk encryption where appropriate. The default database is under the user's home directory in `.gathringg`.

Localhost is not a security boundary against other users or programs on the same machine. Host sign-in uses the database passphrase and issues a bearer token; it is not individual staff authorisation or multi-user isolation. Anyone with the passphrase can sign in and access host functions. Ticket tokens are bearer credentials: anyone with the link can view that ticket's status. Browser history and screenshots may retain ticket URLs. There is no TLS, auditing, or cross-process database coordination. Run only one application instance per database. Do not use real sensitive information. Hospital routing rules and clinical workflows are not implemented; this app does not diagnose. Physical hotspot connectivity and simultaneous hotspot/home Wi-Fi are unverified.

## Ticket origin and future network testing

The `--ticket-origin ORIGIN` option overrides the origin used in ticket QR URLs, but does not itself change binding. It accepts only an HTTP(S) RFC1918 IPv4 origin. A QR code sends its bearer ticket to the configured address; do not use an address you do not control.

For a separately approved, fictional-data-only network experiment, `--visitor-bind PRIVATE_IP --allow-insecure-visitor-http` binds only the visitor listener to that specific local RFC1918 IPv4 address. The admin listener remains on 127.0.0.1. The visitor Host must match the configured IP and visitor port; ticket URLs use that same HTTP origin. Wildcard and public addresses are rejected. This does not configure a firewall, authenticate visitors, isolate interfaces, enable TLS, or prove physical connectivity. HTTP permits network observers to read and alter registrations and ticket URLs. Do not use this option on an untrusted network, and do not assume private addressing prevents access from other networks.

See [docs/pi-test.md](docs/pi-test.md) for the proposed two-Pi test procedure, prerequisites, and safety gates. It does not establish that network or physical-device testing has passed.

## Future handover

A separate design must authenticate and authorise both hosts, encrypt transfer packages independently, preserve original database and record expiry timestamps, and use a trusted lease or explicit transfer-of-ownership mechanism to prevent concurrent active hosts and replay. Offline conflict resolution, key exchange, recovery, and threat modelling remain unsolved. No handover or transfer is implemented.
