from station.archive.closeout import read_stored_report
from station.archive.provenance import OriginUse


def archive_read(connection, report_id):
    return read_stored_report(connection, report_id)


def find_report_origin_uses(connection, report_id, source_id):
    report = archive_read(connection, report_id)
    return tuple(OriginUse(**item) for item in report.origin_uses if item['source_id'] == source_id)
