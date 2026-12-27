# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Telephony's contribution to the privacy hooks of liwan_customers: linked and unlinked calls and recording deletion."""
import io
import json

import openpyxl

from odoo import Command, fields
from odoo.tests import new_test_user, tagged

from .common import AGENT_KEY, AGENT_URL, LiwanTelephonyCase, set_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_customers.models import privacy_hooks as core_hooks
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    RECORDING_FEATURE,
)
from odoo.addons.liwan_telephony.models.privacy_hooks import (
    CALL_KEY,
    OWNER,
    SHARED_CALL_KEY,
    call_domain,
    unlinked_call_domains,
)
from odoo.addons.liwan_telephony.models.telephony_call import RETENTION_CRON
from odoo.addons.liwan_telephony.models.telephony_cron import (
    DELETE_RECORDINGS_PATH,
    SWEEP_RECORDINGS_PATH,
)

CUSTOMER_NAME = 'Sara Alqahtani'
CUSTOMER_PHONE = '+966501112233'
CHILD_PHONE = '+966501112244'
OTHER_PHONE = '+966509998877'
CUSTOMER_EMAIL = 'sara@example.test'


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyPrivacy(LiwanTelephonyCase):
    """The privacy service called as an administrator holding both system admin and telephony manager roles."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_feature(cls, EVENTS_FEATURE)
        set_feature(cls, RECORDING_FEATURE)
        cls.admin = new_test_user(
            cls.env, login='telephony_privacy_admin', password='telephony_privacy_admin_pass_123',
            name='Telephony Privacy Admin', groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.admin, [
            {'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.company.id},
            {'role_id': cls.env.ref('liwan_telephony.role_telephony_manager').id, 'company_id': cls.company.id},
        ])
        cls.customer = cls.env['liwan.customers.service']._liwan_create({
            'name': CUSTOMER_NAME, 'phone': CUSTOMER_PHONE, 'email': CUSTOMER_EMAIL, 'is_company': True,
        })
        cls.child = cls.env['liwan.customers.service']._liwan_create({
            'name': 'Child Contact', 'phone': CHILD_PHONE, 'parent_id': cls.customer.id,
        })
        cls.other_customer = cls.env['liwan.customers.service']._liwan_create({
            'name': 'Other Customer', 'phone': OTHER_PHONE,
        })
        Call = cls.env['liwan.telephony.call']
        # Linked call with a recording and an append-only recording access audit row.
        cls.linked_call = Call.create({
            'linkedid': '1764500000.1',
            'direction': 'in',
            'state': 'ended',
            'remote_number': CUSTOMER_PHONE,
            'partner_id': cls.customer.id,
            'user_id': cls.manager.id,
            'extension_id': cls.extension.id,
            'recording_state': 'available',
            'started_at': '2026-11-25 10:00:00',
            'answered_at': '2026-11-25 10:00:05',
            'ended_at': '2026-11-25 10:01:05',
        })
        cls.listen_entry = cls.env['liwan.telephony.recording.access'].with_user(cls.manager)._liwan_record_listen(
            cls.linked_call,
        )
        # Unlinked call matching the customer's normalized number.
        cls.unlinked_call = Call.create({
            'linkedid': '1764500000.2',
            'direction': 'out',
            'state': 'missed',
            'remote_number': CUSTOMER_PHONE,
            'user_id': cls.phone_user.id,
            'started_at': '2026-11-25 11:00:00',
            'ended_at': '2026-11-25 11:00:30',
        })
        # Unlinked call matching the child contact's normalized number.
        cls.child_unlinked_call = Call.create({
            'linkedid': '1764500000.3',
            'direction': 'in',
            'state': 'ended',
            'remote_number': CHILD_PHONE,
            'started_at': '2026-11-25 12:00:00',
            'ended_at': '2026-11-25 12:02:00',
        })
        # Call explicitly linked to another customer sharing the same phone: must NOT be matched or erased.
        cls.shared_number_other_call = Call.create({
            'linkedid': '1764500000.4',
            'direction': 'in',
            'state': 'ended',
            'remote_number': CUSTOMER_PHONE,
            'partner_id': cls.other_customer.id,
            'started_at': '2026-11-25 13:00:00',
            'ended_at': '2026-11-25 13:01:00',
        })
        # Unrelated unlinked call: must NOT be matched or erased.
        cls.unrelated_call = Call.create({
            'linkedid': '1764500000.5',
            'direction': 'out',
            'state': 'ended',
            'remote_number': OTHER_PHONE,
            'started_at': '2026-11-25 14:00:00',
            'ended_at': '2026-11-25 14:01:00',
        })

    @property
    def service(self):
        return self.env['liwan.customers.privacy.service'].with_user(self.admin)

    def plain_admin(self, login):
        user = new_test_user(
            self.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
        )
        self.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.company.id},
        ])
        return user

    def test_preview_counts_linked_and_unlinked_calls_and_is_complete(self):
        preview = self.service._liwan_erase_preview(self.customer.id)
        self.assertEqual(preview['incomplete'], [])
        by_key = {item['key']: item for item in preview['items']}
        self.assertEqual(
            (by_key[CALL_KEY]['owner'], by_key[CALL_KEY]['action'], by_key[CALL_KEY]['count'], by_key[CALL_KEY]['complete']),
            (OWNER, 'erase', 3, True),
        )

    def test_export_includes_linked_and_unlinked_calls_sheet(self):
        content, _filename, logged = self.service._liwan_export(self.customer.id, 'PDPL access request')
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        self.assertIn('Telephony calls', workbook.sheetnames)
        rows = list(workbook['Telephony calls'].values)
        self.assertEqual(
            rows[0],
            ('id', 'linkedid', 'customer_id', 'direction', 'state', 'remote_number',
             'started_at', 'answered_at', 'ended_at', 'duration_seconds', 'recording_state',
             'line_id', 'queue_id', 'wait_seconds', 'abandoned'),
        )
        by_linkedid = {row[1]: row for row in rows[1:]}
        self.assertEqual(set(by_linkedid), {'1764500000.1', '1764500000.2', '1764500000.3'})
        self.assertEqual(
            (by_linkedid['1764500000.1'][2], by_linkedid['1764500000.1'][3], by_linkedid['1764500000.1'][5],
             by_linkedid['1764500000.1'][9], by_linkedid['1764500000.1'][10]),
            (self.customer.id, 'in', CUSTOMER_PHONE, 65, 'available'),
        )
        self.assertEqual((by_linkedid['1764500000.2'][2], by_linkedid['1764500000.2'][5]), (None, CUSTOMER_PHONE))
        self.assertEqual(logged.counts[CALL_KEY], 3)

    def test_erase_anonymises_calls_keeps_listen_trail_and_expires_recording(self):
        self.set_agent(AGENT_URL, AGENT_KEY)
        deleted_batches = []

        def handler(method, url, payload, headers):
            body = json.loads(payload)
            if url.endswith(DELETE_RECORDINGS_PATH):
                deleted_batches.append(body['linkedids'])
                return {'deleted': body['linkedids'], 'missing': []}
            if url.endswith(SWEEP_RECORDINGS_PATH):
                return {'deleted': []}
            return {}

        self.patch_agent(handler)
        triggers_before = self.env['ir.cron.trigger'].search_count([
            ('cron_id', '=', self.env.ref(RETENTION_CRON).id),
        ])
        preview = self.service._liwan_erase_preview(self.customer.id)
        self.assertEqual(preview['incomplete'], [])
        logged, counts = self.service._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'PDPL erasure')
        self.assertEqual(counts[CALL_KEY], 3)
        self.assertEqual(logged.counts[CALL_KEY], 3)
        self.env.invalidate_all()
        for call in (self.linked_call, self.unlinked_call, self.child_unlinked_call):
            self.assertTrue(call.exists())
            self.assertEqual((call.remote_number, call.partner_id.id), (False, False))
            self.assertTrue(call.anonymised_at)
        # Append-only recording listen trail is preserved (never unlinked).
        self.assertTrue(self.listen_entry.exists())
        self.assertEqual(self.listen_entry.call_id, self.linked_call)
        # Other customers' calls and unrelated unlinked calls stay untouched.
        self.assertEqual(
            (self.shared_number_other_call.remote_number, self.shared_number_other_call.partner_id),
            (CUSTOMER_PHONE, self.other_customer),
        )
        self.assertEqual((self.unrelated_call.remote_number, self.unrelated_call.anonymised_at), (OTHER_PHONE, False))
        # Retention cron was triggered and expires the anonymised call's recording immediately.
        self.assertEqual(
            self.env['ir.cron.trigger'].search_count([('cron_id', '=', self.env.ref(RETENTION_CRON).id)]),
            triggers_before + 1,
        )
        self.assertEqual(self.env['liwan.telephony.cron']._liwan_expire_recordings(), 1)
        self.assertEqual(deleted_batches, [[self.linked_call.linkedid]])
        self.assertEqual(self.linked_call.recording_state, 'expired')
        self.assertEqual(
            self.customer.with_context(active_test=False).name,
            core_hooks.ERASED_NAME % self.customer.id,
        )

    def second_holder(self, **values):
        """Another customer with the number of ``customer``."""
        return self.env['res.partner'].create({
            'name': 'Second Holder', 'phone': CUSTOMER_PHONE, 'liwan_party': True, **values,
        })

    def preview_items(self, customer, service=None):
        # An abstract model's recordset is empty, so it is compared with None and never tested for truth.
        preview = (self.service if service is None else service)._liwan_erase_preview(customer.id)
        self.assertEqual(preview['incomplete'], [])
        return preview, {item['key']: item for item in preview['items']}

    def test_the_unlinked_calls_of_a_shared_number_are_neither_exported_nor_erased(self):
        holder = self.second_holder()
        preview, items = self.preview_items(self.customer)
        self.assertEqual((items[CALL_KEY]['action'], items[CALL_KEY]['count']), ('erase', 2))
        self.assertEqual(items[SHARED_CALL_KEY], {
            'key': SHARED_CALL_KEY, 'owner': OWNER, 'action': 'retain', 'count': 1, 'complete': True,
        })
        self.assertIn(SHARED_CALL_KEY, preview['not_covered'])
        content, _filename, _logged = self.service._liwan_export(self.customer.id, 'Access request')
        rows = list(openpyxl.load_workbook(io.BytesIO(content))['Telephony calls'].values)[1:]
        self.assertEqual({row[1] for row in rows}, {self.linked_call.linkedid, self.child_unlinked_call.linkedid})
        _logged, counts = self.service._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'PDPL erasure')
        self.assertEqual(counts[CALL_KEY], 2)
        self.env.invalidate_all()
        self.assertFalse(self.linked_call.remote_number)
        self.assertEqual(
            (self.unlinked_call.remote_number, self.unlinked_call.anonymised_at), (CUSTOMER_PHONE, False))
        # The erased customer has no number any more, so the call is the other holder's.
        _preview, items = self.preview_items(holder)
        self.assertEqual(items[CALL_KEY]['count'], 1)
        self.assertNotIn(SHARED_CALL_KEY, items)

    def test_the_calls_are_the_customers_again_once_the_other_holder_is_erased(self):
        holder = self.second_holder()
        preview, items = self.preview_items(holder)
        self.assertEqual((items[CALL_KEY]['count'], items[SHARED_CALL_KEY]['count']), (0, 1))
        self.service._liwan_erase(holder.id, preview['token'], holder.name, 'PDPL erasure')
        preview, items = self.preview_items(self.customer)
        self.assertEqual(items[CALL_KEY]['count'], 3)
        self.assertNotIn(SHARED_CALL_KEY, items)
        self.service._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'PDPL erasure')
        self.assertFalse(self.unlinked_call.remote_number)

    def test_an_archived_holder_counts_until_its_number_changes(self):
        holder = self.second_holder(active=False)
        self.assertEqual(self.preview_items(self.customer)[1][SHARED_CALL_KEY]['count'], 1)
        holder.phone = OTHER_PHONE
        items = self.preview_items(self.customer)[1]
        self.assertEqual(items[CALL_KEY]['count'], 3)
        self.assertNotIn(SHARED_CALL_KEY, items)

    def test_a_holder_of_another_company_shares_only_that_companys_calls(self):
        branch = self.env['res.company'].create({'name': 'Holder Branch'})
        self.second_holder(company_id=branch.id)
        Call = self.env['liwan.telephony.call']
        branch_call = Call.with_company(branch).create({
            'linkedid': '1764500004.1', 'direction': 'in', 'state': 'ended',
            'remote_number': CUSTOMER_PHONE, 'company_id': branch.id,
        })
        own, shared = unlinked_call_domains(self.customer)
        self.assertEqual((Call.search(own), Call.search(shared)), (self.unlinked_call, branch_call))

    def test_a_number_only_the_family_shares_is_the_familys(self):
        self.second_holder(parent_id=self.customer.id)
        items = self.preview_items(self.customer)[1]
        self.assertEqual(items[CALL_KEY]['count'], 3)
        self.assertNotIn(SHARED_CALL_KEY, items)

    def test_a_caller_without_the_whole_log_is_told_that_shared_calls_stay(self):
        """They get no count, because theirs would be partial, and the erase is not refused for those calls."""
        first = self.second_holder(name='First Holder', phone='+966507778899')
        self.second_holder(phone='+966507778899')
        plain = self.plain_admin('telephony_privacy_shared')
        self.env['liwan.access.service']._liwan_replace_assignments(plain, [
            {'role_id': self.env.ref(role).id, 'company_id': self.company.id}
            for role in ('liwan_core.role_system_admin', 'liwan_core.role_employee')
        ])
        Call = self.env['liwan.telephony.call']
        own, other = Call.create([
            {'linkedid': f'1764500005.{index}', 'direction': 'in', 'state': 'ended', 'remote_number': '+966507778899',
             'user_id': user.id}
            for index, user in enumerate((plain, self.manager))
        ])
        self.assertEqual(Call.with_user(plain).search([('id', 'in', (own | other).ids)]), own)
        service = self.env['liwan.customers.privacy.service'].with_user(plain)
        preview, items = self.preview_items(first, service)
        self.assertNotIn(SHARED_CALL_KEY, items)
        self.assertIn(SHARED_CALL_KEY, preview['not_covered'])
        service._liwan_erase(first.id, preview['token'], 'First Holder', 'Request')
        self.assertEqual(set((own | other).mapped('remote_number')), {'+966507778899'})

    def test_caller_without_read_all_sees_incomplete_preview_and_is_refused(self):
        plain = self.plain_admin('telephony_privacy_plain')
        service = self.env['liwan.customers.privacy.service'].with_user(plain)
        preview = service._liwan_erase_preview(self.customer.id)
        by_key = {item['key']: item for item in preview['items']}
        self.assertEqual((by_key[CALL_KEY]['complete'], by_key[CALL_KEY]['count']), (False, 0))
        self.assertIn(
            {'key': CALL_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}, preview['incomplete'],
        )
        with self.assertRaises(LiwanAccessRule) as caught:
            service._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.env.invalidate_all()
        self.assertEqual((self.customer.name, self.linked_call.remote_number), (CUSTOMER_NAME, CUSTOMER_PHONE))
        content, _filename, logged = service._liwan_export(self.customer.id, 'Access request')
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        self.assertEqual(workbook.sheetnames[0], 'Not included')
        self.assertIn((CALL_KEY, OWNER, 'caller_cannot_reach_all_records'), list(workbook['Not included'].values)[1:])
        self.assertIn(CALL_KEY, logged.counts['incomplete'])

    def test_caller_with_read_all_but_without_manage_is_refused_before_any_write(self):
        reader = self.plain_admin('telephony_privacy_reader_only')
        read_all_role = self.env['liwan.access.role'].create({
            'key': 'telephony_read_all_only', 'name_ar': 'قراءة المكالمات', 'name_en': 'Telephony read all',
            'type': 'custom',
            'permission_ids': [(6, 0, self.env['liwan.access.permission'].search([
                ('key', 'in', ('telephony.use', 'telephony.calls.read_all')),
            ]).ids)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(reader, [
            {'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.company.id},
            {'role_id': read_all_role.id, 'company_id': self.company.id},
        ])
        service = self.env['liwan.customers.privacy.service'].with_user(reader)
        preview = service._liwan_erase_preview(self.customer.id)
        with self.assertRaises(LiwanAccessRule) as caught:
            service._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertIn(
            {'key': CALL_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'},
            caught.exception.details['incomplete'],
        )
        self.env.invalidate_all()
        self.assertEqual((self.customer.name, self.linked_call.remote_number, self.unlinked_call.remote_number),
                         (CUSTOMER_NAME, CUSTOMER_PHONE, CUSTOMER_PHONE))
        self.assertFalse(self.env['liwan.customers.privacy.request'].search([('partner_id', '=', self.customer.id)]))

    def test_company_scoped_customer_ignores_unlinked_call_in_other_company(self):
        other_company = self.env['res.company'].create({'name': 'Other Telephony Branch'})
        scoped = self.env['res.partner'].create({
            'name': 'Scoped Customer', 'phone': '+966505554433', 'liwan_party': True, 'company_id': self.company.id,
        })
        own_call = self.env['liwan.telephony.call'].create({
            'linkedid': '1764500001.1', 'direction': 'in', 'state': 'ended',
            'remote_number': '+966505554433', 'company_id': self.company.id,
            'started_at': fields.Datetime.now(), 'ended_at': fields.Datetime.now(),
        })
        foreign_call = self.env['liwan.telephony.call'].with_company(other_company).create({
            'linkedid': '1764500001.2', 'direction': 'in', 'state': 'ended',
            'remote_number': '+966505554433', 'company_id': other_company.id,
            'started_at': fields.Datetime.now(), 'ended_at': fields.Datetime.now(),
        })
        preview = self.service._liwan_erase_preview(scoped.id)
        self.assertEqual(preview['incomplete'], [])
        by_key = {item['key']: item for item in preview['items']}
        self.assertEqual((by_key[CALL_KEY]['count'], by_key[CALL_KEY]['complete']), (1, True))
        _logged, counts = self.service._liwan_erase(scoped.id, preview['token'], 'Scoped Customer', 'PDPL erasure')
        self.assertEqual(counts[CALL_KEY], 1)
        self.assertFalse(own_call.remote_number)
        self.assertEqual(foreign_call.remote_number, '+966505554433')

    def test_shared_customer_multi_company_export_and_erase_across_branches(self):
        """A whole-tenant session exports and anonymises a shared customer's calls across root and every branch."""
        branch = self.env['res.company'].create({'name': 'Telephony Privacy Branch', 'parent_id': self.company.id})
        self.env['liwan.tenant.branch'].create({
            'branch_uid': f'privacy-tel-{branch.id}', 'company_id': branch.id, 'operation_id': 'privacy-test',
        })
        everywhere = self.company | branch
        tenant_admin = new_test_user(
            self.env, login='telephony_privacy_tenant', password='telephony_privacy_tenant_pass_123',
            name='Tenant Telephony Admin', groups='liwan_core.group_employee',
            company_id=self.company.id, company_ids=[Command.set(everywhere.ids)],
        )
        for company in everywhere:
            for role in ('liwan_core.role_system_admin', 'liwan_telephony.role_telephony_manager'):
                self.env['liwan.access.assignment'].create({
                    'user_id': tenant_admin.id, 'role_id': self.env.ref(role).id, 'company_id': company.id,
                })
        branch_call = self.env['liwan.telephony.call'].with_company(branch).create({
            'linkedid': '1764500002.1', 'direction': 'in', 'state': 'ended',
            'remote_number': CUSTOMER_PHONE, 'partner_id': self.customer.id, 'company_id': branch.id,
            'started_at': '2026-11-26 09:00:00', 'ended_at': '2026-11-26 09:01:00',
        })
        gate = ((('customers.erase',), 'all'),)
        whole = self.env['liwan.customers.privacy.service'].with_user(tenant_admin).with_context(
            allowed_company_ids=everywhere.ids, liwan_capability_scope=gate,
        )
        one_branch = whole.with_context(allowed_company_ids=branch.ids)
        # Single-branch session is refused for a shared customer.
        branch_preview = one_branch._liwan_erase_preview(self.customer.id)
        self.assertEqual(branch_preview['reach'], {'shared': True, 'covers_all': False})
        with self.assertRaises(LiwanAccessRule) as caught:
            one_branch._liwan_erase(self.customer.id, branch_preview['token'], CUSTOMER_NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        # Whole-tenant session exports and erases calls across both root and branch.
        content, _filename, logged = whole._liwan_export(self.customer.id, 'Whole tenant export')
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        exported_linkedids = {row[1] for row in list(workbook['Telephony calls'].values)[1:]}
        self.assertIn(branch_call.linkedid, exported_linkedids)
        self.assertEqual(logged.counts[CALL_KEY], 4)
        preview = whole._liwan_erase_preview(self.customer.id)
        self.assertEqual((preview['reach'], preview['incomplete']), ({'shared': True, 'covers_all': True}, []))
        _logged, counts = whole._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'PDPL erasure')
        self.assertEqual(counts[CALL_KEY], 4)
        self.env.invalidate_all()
        self.assertEqual((branch_call.remote_number, branch_call.partner_id.id), (False, False))
        self.assertTrue(branch_call.anonymised_at)

    def test_parent_and_child_in_different_companies_do_not_cross_match_unlinked_calls(self):
        """Each party's unlinked phone clause stays scoped to that party's own company."""
        company_b = self.env['res.company'].create({'name': 'Cross Scope Branch B'})
        parent = self.env['res.partner'].create({
            'name': 'Company A Parent', 'phone': '+966506661111', 'liwan_party': True,
            'is_company': True, 'company_id': self.company.id,
        })
        child = self.env['res.partner'].create({
            'name': 'Company B Child', 'phone': '+966506662222', 'liwan_party': True,
            'parent_id': parent.id, 'company_id': company_b.id,
        })
        Call = self.env['liwan.telephony.call']
        own_parent_call = Call.create({
            'linkedid': '1764500003.1', 'direction': 'in', 'state': 'ended',
            'remote_number': '+966506661111', 'company_id': self.company.id,
        })
        own_child_call = Call.with_company(company_b).create({
            'linkedid': '1764500003.2', 'direction': 'in', 'state': 'ended',
            'remote_number': '+966506662222', 'company_id': company_b.id,
        })
        # Cross-company calls carrying the other party's phone must NOT match.
        cross_parent_in_b = Call.with_company(company_b).create({
            'linkedid': '1764500003.3', 'direction': 'in', 'state': 'ended',
            'remote_number': '+966506661111', 'company_id': company_b.id,
        })
        cross_child_in_a = Call.create({
            'linkedid': '1764500003.4', 'direction': 'in', 'state': 'ended',
            'remote_number': '+966506662222', 'company_id': self.company.id,
        })
        matched = Call.search(call_domain(parent | child))
        self.assertEqual(matched, own_parent_call | own_child_call)
        self.assertNotIn(cross_parent_in_b, matched)
        self.assertNotIn(cross_child_in_a, matched)
