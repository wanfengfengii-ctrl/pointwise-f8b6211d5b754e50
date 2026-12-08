from station.archive.closeout import closeout, init_reports
from station.archive.readback import archive_read, find_report_origin_uses
from station.db import Problem, identifier, open_database, transaction
from station.http import JsonHandler, StationServer


class ArchiveHTTPHandler(JsonHandler):
    def dispatch(self, method, parts, body):
        with open_database(self.server.database) as connection:
            match (method, *parts):
                case ('POST', 'closeouts'):
                    run_id = identifier(body.get('run_id'), 'run_id')
                    request_id = identifier(body.get('request_id'), 'request_id')
                    report_id = closeout(connection, run_id, request_id, **self.server.configuration)
                    return {'report_id': report_id}
                case ('GET', 'reports', report_id):
                    return archive_read(connection, identifier(report_id, 'report_id'))
                case ('GET', 'reports', report_id, 'origins', source_id):
                    report_id = identifier(report_id, 'report_id')
                    source_id = identifier(source_id, 'source_id')
                    return {'uses': find_report_origin_uses(connection, report_id, source_id)}
                case _:
                    raise Problem(404, 'unknown_endpoint')


def serve_archive(database, program_db, air_db, monitor_db, port=0):
    with open_database(database) as connection, transaction(connection):
        init_reports(connection)
    paths = {'program_db': program_db, 'air_db': air_db, 'monitor_db': monitor_db}
    return StationServer(port, ArchiveHTTPHandler, database, paths)
