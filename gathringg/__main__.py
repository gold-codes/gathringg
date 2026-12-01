import argparse
import asyncio
import getpass
import ipaddress
from pathlib import Path

import uvicorn
from .app import create_app


def validate_visitor_bind(value, allow_insecure):
    if value == '127.0.0.1':
        return value
    try:
        address = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        raise ValueError(
            'Visitor bind must be a specific RFC1918 IPv4 address'
        ) from None
    if not any(
        address in ipaddress.IPv4Network(net)
        for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')
    ):
        raise ValueError('Visitor bind must be a specific RFC1918 IPv4 address')
    if not allow_insecure:
        raise ValueError('Network HTTP requires --allow-insecure-visitor-http')
    return str(address)


async def serve(app, admin_port, visitor_port, visitor_bind='127.0.0.1'):
    app.state.visitor_origin = f'http://{visitor_bind}:{visitor_port}'
    if visitor_bind != '127.0.0.1':
        from .visitor import VisitorGate

        app.state.visitor_app = VisitorGate(
            app, authority=f'{visitor_bind}:{visitor_port}'
        )
    servers = [
        uvicorn.Server(
            uvicorn.Config(
                app,
                host='127.0.0.1',
                port=admin_port,
                access_log=False,
                proxy_headers=False,
            )
        ),
        uvicorn.Server(
            uvicorn.Config(
                app.state.visitor_app,
                host=visitor_bind,
                port=visitor_port,
                access_log=False,
                proxy_headers=False,
            )
        ),
    ]
    tasks = [asyncio.create_task(server.serve()) for server in servers]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for server in servers:
            server.should_exit = True
        await asyncio.gather(*tasks, return_exceptions=True)


def main():
    parser = argparse.ArgumentParser(description='Run Gathringg on localhost only')
    parser.add_argument(
        '--database', default=str(Path.home() / '.gathringg' / 'data.sqlite')
    )
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--visitor-port', type=int, default=8001)
    parser.add_argument(
        '--visitor-bind',
        default='127.0.0.1',
        help='Specific local RFC1918 IPv4 address for visitor-only HTTP',
    )
    parser.add_argument(
        '--allow-insecure-visitor-http',
        action='store_true',
        help='Acknowledge network HTTP is unencrypted; fictional data only',
    )
    parser.add_argument(
        '--ticket-origin',
        help='RFC1918 HTTP(S) QR origin; does not enable network access',
    )
    args = parser.parse_args()
    if (
        not (1 <= args.port <= 65535 and 1 <= args.visitor_port <= 65535)
        or args.port == args.visitor_port
    ):
        parser.error('Ports must be distinct and between 1 and 65535')
    try:
        visitor_bind = validate_visitor_bind(
            args.visitor_bind, args.allow_insecure_visitor_http
        )
    except ValueError as exc:
        parser.error(str(exc))
    if (
        visitor_bind != '127.0.0.1'
        and args.ticket_origin
        and args.ticket_origin != f'http://{visitor_bind}:{args.visitor_port}'
    ):
        parser.error('Network ticket origin must match the visitor HTTP listener')
    password = getpass.getpass('Database passphrase (keep it safe): ')
    ticket_origin = args.ticket_origin or (
        f'http://{visitor_bind}:{args.visitor_port}'
        if visitor_bind != '127.0.0.1'
        else None
    )
    app = create_app(Path(args.database), password, ticket_origin=ticket_origin)
    asyncio.run(serve(app, args.port, args.visitor_port, visitor_bind))


if __name__ == '__main__':
    main()
