# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import ref
from odoo.addons.liwan_finance.serializers.account import dump_booking_line


def dump_posting_preview(run, settings, lines, warnings):
    env = run.env
    currency = run.company_id.currency_id
    return {
        'entry_detail': settings.entry_detail,
        'date': run.date_end.isoformat(),
        'journal': ref(settings.journal_id),
        'lines': [{**dump_booking_line(env, line), 'employee': ref(env['hr.employee'].browse(line['employee_id']))} for line in lines],
        'debit': currency.round(sum(line['debit'] for line in lines)),
        'credit': currency.round(sum(line['credit'] for line in lines)),
        'warnings': [{'code': warning['code'], 'employee': ref(warning['employee'])} for warning in warnings],
    }
