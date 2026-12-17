# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    journals = env['account.journal'].with_context(active_test=False).search([('type', '=', 'bank')])
    journals._liwan_fill_check_accounts()
    journals.filtered(lambda journal: not journal.check_sequence_id)._create_check_sequence()
