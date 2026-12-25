# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_integrations_sa.tests.events_race_common import EventRaceMixin


@tagged('post_install', '-at_install', 'liwan')
class TestCustomerEraseRace(EventRaceMixin, TransactionCase):
    """The same races against the whole erase of the privacy service: preview, token, plan and hooks."""

    def partner_values(self):
        return {**super().partner_values(), 'liwan_party': True, 'company_id': self.company_id}

    def erase(self, env):
        service = env['liwan.customers.privacy.service']
        preview = service._liwan_erase_preview(self.partner_id)
        self.assertEqual(preview['incomplete'], [])
        return service._liwan_erase(self.partner_id, preview['token'], self.partner(env).name, 'Race')

    def discard_fixtures(self):
        self.committed(
            lambda env: env['liwan.customers.privacy.request'].search([('partner_id', '=', self.partner_id)]).unlink(),
        )
        super().discard_fixtures()
