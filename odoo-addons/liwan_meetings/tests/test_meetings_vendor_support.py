# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields
from odoo.exceptions import AccessDenied
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanMeetingsCase
from odoo.addons.liwan_meetings.models.meeting_access_service import (
    MEETINGS_PERMISSIONS,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SUPPORT_PASSWORD = 'meetings_support_pass_123'


@tagged('post_install', '-at_install', 'liwan')
class TestMeetingsVendorSupport(LiwanMeetingsCase):
    """Vendor support administers meetings while the tenant keeps support access on."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = new_test_user(
            cls.env, login='meetings_support_live', password=SUPPORT_PASSWORD,
            groups='base.group_user,liwan_core.group_vendor_support', company_id=cls.env.company.id,
            company_ids=[Command.set(cls.env.company.ids)],
        )

    def set_support_access(self, enabled):
        self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write({
            'support_access_enabled': enabled,
        })

    def sign_in_support(self):
        self.set_support_access(True)
        self.authenticate(self.support.login, SUPPORT_PASSWORD)

    def test_support_holds_every_meetings_permission(self):
        effective = self.env['liwan.access.service'].with_user(self.support).with_company(self.env.company)
        self.assertEqual(effective._liwan_capability_keys() & MEETINGS_PERMISSIONS, set(MEETINGS_PERMISSIONS))
        self.assertFalse(self.support.has_group('liwan_platform.group_maintenance_manager'))

    def test_support_lists_creates_and_deletes_meetings(self):
        foreign = self.env['liwan.meeting.minute'].create({
            'name': 'Board', 'organizer_id': self.manager.id, 'meeting_date': fields.Date.today(),
        })
        self.sign_in_support()
        listed = self.api('GET', '/api/v1/meetings')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertIn(foreign.id, [item['id'] for item in listed.json()['items']])
        created = self.api('POST', '/api/v1/meetings', {
            'name': 'Support meeting', 'meeting_date': fields.Date.to_string(fields.Date.today()),
        })
        self.assertEqual(created.status_code, 201, created.text)
        deleted = self.api('DELETE', f'/api/v1/meetings/{foreign.id}')
        self.assertEqual(deleted.status_code, 204, deleted.text)
        self.assertFalse(foreign.exists())

    def test_support_edits_a_draft_and_leaves_its_confirmation_to_the_organizer(self):
        # The organizer reads meetings through the employee role, as every member of a tenant does.
        self.env['liwan.access.service']._liwan_replace_assignments(self.manager, [{
            'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.env.company.id,
        }])
        meeting = self.env['liwan.meeting.minute'].create({
            'name': 'Review', 'organizer_id': self.manager.id, 'meeting_date': fields.Date.today(),
        })
        path = f'/api/v1/meetings/{meeting.id}'
        self.sign_in_support()
        seen = self.api('GET', path).json()
        self.assertEqual((seen['can_edit'], seen['can_manage'], seen['can_confirm']), (True, True, False))
        refused = self.api('POST', f'{path}/confirm', {})
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'support_cannot_decide'), refused.text)
        self.assertEqual(meeting.state, 'draft')
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        self.assertTrue(self.api('GET', path).json()['can_confirm'])
        confirmed = self.api('POST', f'{path}/confirm', {})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual((confirmed.json()['state'], confirmed.json()['can_confirm']), ('confirmed', False))

    def test_support_reads_the_meetings_settings(self):
        self.sign_in_support()
        response = self.api('GET', '/api/v1/meetings/settings')
        self.assertEqual(response.status_code, 200, response.text)

    def test_support_cannot_sign_in_while_support_access_is_off(self):
        self.set_support_access(False)
        with self.assertRaises(AccessDenied):
            self.authenticate(self.support.login, SUPPORT_PASSWORD)

    def test_support_follows_no_meeting_it_creates_or_comments_on(self):
        for user, follows in ((self.support, False), (self.manager, True)):
            with self.subTest(user=user.login):
                meeting = self.env['liwan.meeting.minute'].with_user(user).sudo().create({
                    'name': 'Followed', 'organizer_id': user.id, 'meeting_date': fields.Date.today(),
                })
                self.assertEqual(user.partner_id in meeting.message_partner_ids, follows)
                meeting.message_post(body='Seen', message_type='comment', subtype_xmlid='mail.mt_comment')
                self.assertEqual(user.partner_id in meeting.message_partner_ids, follows)
