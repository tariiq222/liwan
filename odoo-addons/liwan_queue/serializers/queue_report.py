# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.serializers.common import parse_iso_date

MAX_REPORT_DAYS = 92


def parse_report_range(args, today):
    """``(first_day, last_day)`` of the ``from`` and ``to`` query arguments; each one left out is TODAY."""
    first_day = parse_iso_date(args.get('from'), 'from') or today
    last_day = parse_iso_date(args.get('to'), 'to') or today
    if last_day < first_day:
        raise ApiError(422, 'invalid', 'must not be before from', field='to')
    if (last_day - first_day).days >= MAX_REPORT_DAYS:
        raise ApiError(422, 'invalid', 'the range is at most %d days' % MAX_REPORT_DAYS, field='to')
    return first_day, last_day


def dump_report(report, lang):
    """The report for a caller who reads LANG."""
    service_name = 'name_ar' if (lang or '').startswith('ar') else 'name_en'
    return {
        'from': report['first_day'].isoformat(),
        'to': report['last_day'].isoformat(),
        'by_queue': [_dump_row(row, service_name) for row in report['by_queue']],
        'by_point': [_dump_row(row, 'label') for row in report['by_point']],
        'by_agent': [_dump_row(row, 'name') for row in report['by_agent']],
    }


def _dump_row(row, name_field):
    return {
        'id': row['record'].id,
        'name': row['record'][name_field],
        'issued': row['issued'],
        'called': row['called'],
        'served': row['served'],
        'no_show': row['no_show'],
        'cancelled': row['cancelled'],
        'transferred': row['transferred'],
        'avg_wait_seconds': row['avg_wait_seconds'],
        'avg_service_seconds': row['avg_service_seconds'],
    }
