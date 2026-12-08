import json
from dataclasses import asdict, dataclass

from station.air.load import read_air_run
from station.air.receipts import list_air_receipts
from station.archive.coverage import require_public_coverage
from station.archive.provenance import verify_air_origins
from station.db import Problem, encode, open_database, transaction
from station.monitor.receipts import list_monitor_receipts


@dataclass(frozen=True)
class Report:
    report_id: str
    run_id: str
    release_id: str
    public_receipts: list[dict]
    monitor_receipts: list[dict]
    origin_uses: list[dict]


def init_reports(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS reports (
            report_id TEXT PRIMARY KEY NOT NULL,
            run_id TEXT NOT NULL UNIQUE,
            payload TEXT NOT NULL
        )
    ''')


def closeout(connection, run_id, request_id, *, air_db, program_db, monitor_db):
    with transaction(connection):
        previous = connection.execute('SELECT run_id FROM reports WHERE report_id = ?',
                                      (request_id,)).fetchone()
        if previous is not None:
            if previous['run_id'] != run_id:
                raise Problem(409, 'closeout_request_conflict', request_id=request_id)
            return request_id
        signed = connection.execute('SELECT report_id FROM reports WHERE run_id = ?',
                                    (run_id,)).fetchone()
        if signed is not None:
            raise Problem(409, 'air_run_already_closed', report_id=signed['report_id'])
        with open_database(air_db, readonly=True) as air, transaction(air, write=False):
            run = read_air_run(air, run_id)
            public = list_air_receipts(air, run_id)
            require_public_coverage(run, public)
        with open_database(program_db, readonly=True) as program, transaction(program, write=False):
            origins = verify_air_origins(program, run, public)
        release_id = run.release.release_id
        with open_database(monitor_db, readonly=True) as monitor:
            ordinary = list_monitor_receipts(monitor, release_id=release_id)
        report = Report(request_id, run_id, release_id, [asdict(item) for item in public],
                        [asdict(item) for item in ordinary], [asdict(item) for item in origins])
        connection.execute('INSERT INTO reports VALUES (?, ?, ?)', (request_id, run_id, encode(report)))
        return report.report_id


def read_stored_report(connection, report_id):
    row = connection.execute('SELECT payload FROM reports WHERE report_id = ?', (report_id,)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_report', report_id=report_id)
    return Report(**json.loads(row['payload']))
