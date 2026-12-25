# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .common import LiwanCrmCase
from odoo.addons.liwan_api.tests.support_settings import (
    PASSWORD,
    SupportSettingsMixin,
    allow_support_approvals,
)

INTAKES = '/api/v1/crm/intakes'


@tagged('post_install', '-at_install', 'liwan')
class TestCrmApprovalSettings(SupportSettingsMixin, LiwanCrmCase):
    """The price policy, who sees which opportunity and who is given one belong to the customer."""

    settings_path = '/api/v1/crm/settings'
    settings_model = 'liwan.crm.settings'
    manage_capability = 'crm.settings.manage'
    protected_settings = {
        'discount_allowed': True, 'discount_max_percent': 10, 'price_above_list': 'everyone', 'visibility': 'all',
        'view_log_enabled': True, 'view_log_retention_months': 6,
    }
    open_settings = {'followup_attempts': 5, 'recycle_after_days': 45}

    def settings_body(self, values, state):
        return {'values': values, 'revision': state['revision']}

    def assert_setting_closed(self, name):
        record = self.stored_settings()
        before = record[name]
        value = self.protected_settings[name]
        self.assert_approval_refused(self.save_settings(self.settings_support, {name: value}))
        self.assert_approval_refused_in_orm(lambda: record.with_user(self.settings_support).sudo().write({name: value}))
        self.env.invalidate_all()
        self.assertEqual(record[name], before)

    def test_support_allows_no_discount(self):
        self.assert_setting_closed('discount_allowed')

    def test_support_raises_no_discount_maximum(self):
        self.assert_setting_closed('discount_max_percent')

    def test_support_opens_no_price_above_the_list(self):
        self.assert_setting_closed('price_above_list')

    def test_support_widens_no_visibility(self):
        self.assert_setting_closed('visibility')

    def test_support_switches_no_view_log(self):
        self.assert_setting_closed('view_log_enabled')

    def test_support_moves_no_view_log_retention(self):
        self.assert_setting_closed('view_log_retention_months')

    def test_support_names_nobody_in_the_distribution_pool(self):
        record = self.stored_settings()
        self.assert_approval_refused(self.save_settings(self.settings_support, {'distribution_user_ids': self.agent.ids}))
        self.assert_approval_refused_in_orm(lambda: record.with_user(self.settings_support).sudo().write({
            'distribution_user_ids': [Command.set(self.agent.ids)],
        }))
        self.env.invalidate_all()
        self.assertFalse(record.distribution_user_ids)

    def test_support_applies_no_preset_that_changes_the_price_policy(self):
        record = self.stored_settings()
        self.authenticate(self.settings_support.login, PASSWORD)
        self.assert_approval_refused(self.api('PATCH', self.settings_path, {
            'revision': self.settings_state()['revision'], 'preset': 'professional_services',
        }))
        self.env.invalidate_all()
        self.assertEqual((record.preset, record.discount_allowed), ('phone_packages', False))

    def test_support_changes_no_owner_of_an_intake(self):
        intake = self.env['crm.lead.intake'].create({
            'name': 'Web', 'mode': 'server', 'source_id': self.env['utm.source'].search([], limit=1).id, 'user_id': self.agent.id,
        })
        self.authenticate(self.settings_support.login, PASSWORD)

        def save(**values):
            self.env.invalidate_all()
            return self.api('PATCH', f'{INTAKES}/{intake.id}', {'revision': intake.revision, **values})
        for owner in (self.agent2.id, None):
            with self.subTest(owner=owner):
                self.assert_approval_refused(save(user_id=owner))
                self.assert_approval_refused_in_orm(
                    lambda: intake.with_user(self.settings_support).sudo().write({'user_id': owner}),
                )
        self.assert_approval_refused_in_orm(intake.with_user(self.settings_support).sudo().unlink)
        for values in ({'user_id': self.agent.id, 'name': 'Web form'}, {'active': False}, {'active': True}):
            saved = save(**values)
            self.assertEqual(saved.status_code, 200, saved.text)
        self.env.invalidate_all()
        self.assertEqual((intake.user_id, intake.name), (self.agent, 'Web form'))
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        changed = save(user_id=self.agent2.id)
        self.assertEqual((changed.status_code, changed.json()['user_id']), (200, self.agent2.id), changed.text)
        self.assertEqual(self.support_entries().after['values'], {'user_id': self.agent2.id})

    def test_support_names_the_first_owner_of_an_intake(self):
        self.authenticate(self.settings_support.login, PASSWORD)
        body = {'name': 'Web', 'mode': 'server', 'source_id': self.env['utm.source'].search([], limit=1).id}
        bare = self.api('POST', INTAKES, body)
        owned = self.api('POST', INTAKES, {**body, 'name': 'Owned', 'user_id': self.agent.id})
        self.assertEqual((bare.status_code, owned.status_code, owned.json()['user_id']), (201, 201, self.agent.id), owned.text)
        named = self.api('PATCH', f"{INTAKES}/{bare.json()['id']}", {'revision': bare.json()['revision'], 'user_id': self.agent.id})
        self.assertEqual((named.status_code, named.json()['user_id']), (200, self.agent.id), named.text)
        self.assertFalse(self.support_entries())
