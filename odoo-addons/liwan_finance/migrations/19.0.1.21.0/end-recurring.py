# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_finance.models import approval_control as control
from odoo.addons.liwan_finance.models.recurring_schedule import PERIODIC

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    drafts = env['account.move'].search([('state', '=', 'draft'), ('auto_post', '!=', 'no')], order='id')
    companies = drafts.filtered(lambda move: move.auto_post in PERIODIC).company_id
    for company in companies:
        settings = env['liwan.finance.settings'].with_company(company)._liwan_ensure(company)
        if not settings.module_recurring:
            settings.write({'module_recurring': True})
            _logger.info('Enabled existing periodic schedules for company %s', company.id)
    missing = drafts.filtered(lambda move: not move.liwan_recurring_author_id and move.create_uid)
    for move in missing:
        # Only this one metadata field may be added to an already frozen draft during upgrade.
        with marked(env, {control._CONTROL: [control._mark(move)]}):
            move.with_context(skip_invoice_sync=True)._liwan_schedule_write({'liwan_recurring_author_id': move.create_uid.id})
    if missing:
        _logger.info('Inferred schedule author from create_uid for drafts %s', missing.ids)
