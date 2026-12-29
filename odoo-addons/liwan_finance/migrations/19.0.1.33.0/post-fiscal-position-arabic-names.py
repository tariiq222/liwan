# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Give the Saudi fiscal positions of charts loaded before this version their Arabic names; a name already in Arabic stays."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    api.Environment(cr, SUPERUSER_ID, {})['account.chart.template']._load_translations()
