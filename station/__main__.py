import argparse
from pathlib import Path

from station.air.service import serve_air
from station.archive.service import serve_archive
from station.monitor.service import serve_monitor
from station.program.service import serve_program


def main():
    parser = argparse.ArgumentParser(description='Run a local station rehearsal service')
    services = parser.add_subparsers(dest='service', required=True)
    for name in ('program', 'air', 'monitor', 'archive'):
        service = services.add_parser(name)
        service.add_argument('--database', type=Path, required=True)
        service.add_argument('--port', type=int, default=0)
        if name in ('air', 'monitor'):
            service.add_argument('--program-url', required=True)
        if name == 'archive':
            service.add_argument('--program-db', type=Path, required=True)
            service.add_argument('--air-db', type=Path, required=True)
            service.add_argument('--monitor-db', type=Path, required=True)
    args = parser.parse_args()
    match args.service:
        case 'program':
            server = serve_program(args.database, args.port)
        case 'air':
            server = serve_air(args.database, args.program_url, args.port)
        case 'monitor':
            server = serve_monitor(args.database, args.program_url, args.port)
        case 'archive':
            server = serve_archive(args.database, args.program_db, args.air_db, args.monitor_db, args.port)
    with server:
        print(server.url, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
