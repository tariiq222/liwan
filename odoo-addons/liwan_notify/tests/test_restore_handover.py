# Part of Odoo. See LICENSE file for full copyright and licensing details.
from dataclasses import replace
from datetime import timedelta
from unittest.mock import MagicMock, patch

from odoo import SUPERUSER_ID, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from .test_mail_domain import DomainFixture
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_domain_provider import MailProviderError
from odoo.addons.liwan_notify.models.mail_mail import RETENTION
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_platform.models.restore_handover import RestoreBinding

TENANT = '11111111-1111-4111-8111-111111111111'
DATABASE = '22222222-2222-4222-8222-222222222222'
OPERATION = '33333333-3333-4333-8333-333333333333'
CANDIDATE = '44444444-4444-4444-8444-444444444444'
QUARANTINED = 'liwan_restore_quarantine'


@tagged('post_install', '-at_install', 'liwan')
class TestNotifyRestoreHandover(TransactionCase):
    def setUp(self):
        super().setUp()
        self.restore_profile = self.env.ref('liwan_platform.tenant_profile').with_user(SUPERUSER_ID)
        self.binding = RestoreBinding(TENANT, DATABASE, OPERATION, CANDIDATE)
        self.env['ir.config_parameter'].set_param('liwan.control.tenant_id', TENANT)
        self.env['ir.config_parameter'].set_param('database.uuid', DATABASE)
        self.env['ir.config_parameter'].set_param('mail.default.from', 'sender@example.com')
        self.send_service = self.env['liwan.mail.send']
        self.partner = self.env['res.partner'].create({'name': 'Restore mail source'})

    def _queue(self, *, attachments=(('private.txt', b'Private attachment'),), **changes):
        with patch.object(type(self.env['mail.mail']), 'send_after_commit', autospec=True):
            row = self.send_service._liwan_send(
                'res.partner', self.partner.id, 'test.restore', ['recipient@example.com'],
                'Private subject', '<p>Private body</p>', sensitive=True,
                attachments=attachments,
            )
        if row:
            row.write(changes)
        return row

    def _hold(self):
        self.restore_profile._liwan_restore_begin_hold(self.binding)

    def _facts(self):
        return self.restore_profile._liwan_notify_restore_facts(self.binding)

    def _quarantine(self, facts=None, binding=None):
        return self.restore_profile._liwan_notify_restore_quarantine(binding or self.binding, facts or self._facts())

    def _transport(self):
        server = type(self.env['ir.mail_server'])
        return patch.object(server, '_connect__', autospec=True, side_effect=AssertionError('SMTP must remain closed'))

    def test_hold_blocks_new_mail_without_creating_rows(self):
        self._hold()
        before = self.env['mail.mail'].search_count([])
        self.assertFalse(self._queue())
        self.assertEqual(self.env['mail.mail'].search_count([]), before)

    def test_hold_preserves_waiting_and_retry_rows_at_send_dispatch_and_retry(self):
        waiting = self._queue()
        failed = self._queue(state='exception', failure_type='mail_smtp')
        before = (waiting.state, failed.state, failed.liwan_attempts, waiting.body_html)
        self._hold()
        with self._transport(), patch.object(type(self.env['ir.mail_server']), '_disable_send', return_value=False):
            waiting.send()
            waiting._send(smtp_session=MagicMock())
            self.env['mail.mail']._liwan_retry_failed()
        self.assertEqual((waiting.state, failed.state, failed.liwan_attempts, waiting.body_html), before)

    def test_ordinary_suspension_still_queues_and_retries(self):
        self.restore_profile.with_context(**{OPERATOR_CONTEXT: True}).write({'status': 'suspended'})
        # A suspended tenant cannot claim new attachment storage; its existing
        # attachment-free mail contract still queues and retries.
        row = self._queue(attachments=(), state='exception', failure_type='mail_smtp')
        self.env['mail.mail']._liwan_retry_failed()
        self.assertEqual((row.state, row.liwan_attempts), ('outgoing', 2))

    def test_quarantine_covers_deferred_and_domain_retry_and_preserves_real_weight(self):
        now = fields.Datetime.now()
        outgoing = self._queue()
        deferred = self._queue(scheduled_date=now + timedelta(days=1))
        retry = self._queue(state='exception', failure_type='unknown', failure_reason='mail_paused', liwan_attempts=3)
        final = self._queue(state='exception', failure_type='mail_email_invalid')
        rows = outgoing | deferred | retry
        notifications = self.env['mail.notification'].create([
            {'mail_message_id': row.mail_message_id.id, 'res_partner_id': self.partner.id,
             'mail_mail_id': row.id, 'notification_type': 'email', 'notification_status': 'ready'} for row in rows
        ])
        attachments = rows.attachment_ids
        count = self.env['mail.mail'].search_count([])
        start, end = self.send_service._liwan_day_bounds(now, self.send_service._liwan_zone())
        before = self.send_service._liwan_load(self.env['mail.mail'], start, end)
        attempts = rows.mapped('liwan_attempts')
        self._hold()
        self._quarantine()
        self.assertEqual(rows.mapped('state'), ['exception', 'exception', 'exception'])
        self.assertEqual(rows.mapped('failure_type'), [QUARANTINED] * 3)
        self.assertEqual(rows.mapped('liwan_attempts'), attempts)
        self.assertEqual(notifications.mapped('notification_status'), ['canceled'] * 3)
        self.assertFalse(any(rows.mapped('body_html')))
        self.assertFalse(attachments.exists())
        self.assertEqual(final.failure_type, 'mail_email_invalid')
        self.assertEqual(self.env['mail.mail'].search_count([]), count)
        self.assertEqual(self.send_service._liwan_load(self.env['mail.mail'], start, end), before)
        self.assertFalse(rows.filtered_domain(self.env['mail.mail']._liwan_retry_domain()))
        self._quarantine()  # Re-snapshot and replay cannot make a row deliverable.
        self.assertEqual(rows.mapped('failure_type'), [QUARANTINED] * 3)

    def test_quarantine_marker_cannot_be_forged_or_its_accounting_cleared(self):
        row = self._queue()
        for values in ({'failure_type': QUARANTINED},):
            with self.assertRaises(AccessError):
                row.write(values)
            with self.assertRaises(AccessError):
                self.env['mail.mail'].create(values)
        with self.assertRaises(AccessError):
            self.env['mail.mail'].with_context(default_failure_type=QUARANTINED).create({'subject': 'x'})
        self.env['ir.default'].set('mail.mail', 'failure_type', QUARANTINED)
        with self.assertRaises(AccessError):
            self.env['mail.mail'].create({'subject': 'x'})
        self.env['ir.default'].set('mail.mail', 'failure_type', False)
        self._hold()
        self._quarantine()
        for values in ({'state': 'outgoing'}, {'state': 'cancel'}, {'failure_type': False},
                       {'liwan_weight': 0}, {'liwan_kind': False}, {'scheduled_date': False}):
            with self.subTest(values=values), self.assertRaises(AccessError):
                row.write(values)
        with self.assertRaises(AccessError):
            row.unlink()
        with self.assertRaises(AccessError):
            row.mail_message_id.unlink()

    def test_unknown_foreign_changed_or_unheld_facts_refuse_without_mutation(self):
        row = self._queue()
        facts = self._facts()
        with self.assertRaises(ValidationError):
            self._quarantine(facts)
        self._hold()
        facts = self._facts()
        before = (row.state, row.liwan_weight, row.body_html, row.attachment_ids.ids)
        for invalid in (object(), replace(facts, binding=replace(self.binding, tenant_id=DATABASE)), replace(facts, version=999)):
            with self.assertRaises(ValidationError):
                self._quarantine(invalid)
        with self.assertRaises(ValidationError):
            self._quarantine(facts, replace(self.binding, candidate_id=TENANT))
        row.write({'liwan_weight': row.liwan_weight + 1})
        with self.assertRaises(ValidationError):
            self._quarantine(facts)
        self.assertEqual((row.state, row.body_html, row.attachment_ids.ids), (before[0], before[2], before[3]))

    def test_missing_weight_or_schedule_refuses_all_rows_atomically(self):
        first, invalid = self._queue(), self._queue(liwan_weight=0)
        self._hold()
        with self.assertRaises(ValidationError):
            self._quarantine()
        self.assertEqual((first.state, invalid.state), ('outgoing', 'outgoing'))
        invalid.write({'liwan_weight': 1, 'scheduled_date': False})
        with self.assertRaises(ValidationError):
            self._quarantine()
        self.assertEqual((first.state, invalid.state), ('outgoing', 'outgoing'))

    def test_limits_changed_since_snapshot_refuse_without_lowering_configuration(self):
        row = self._queue()
        self._hold()
        facts = self._facts()
        self.env['ir.config_parameter'].set_param('liwan_notify.mail_daily_ceiling', '17')
        with self.assertRaises(ValidationError):
            self._quarantine(facts)
        self.assertEqual(row.state, 'outgoing')
        self.assertEqual(self.env['ir.config_parameter'].get_param('liwan_notify.mail_daily_ceiling'), '17')

    def test_inspection_neither_scrubs_nor_quarantines_and_has_no_message_contents(self):
        row = self._queue()
        self._hold()
        before = (row.state, row.body_html, row.attachment_ids.ids, row.liwan_attempts)
        facts = self._facts()
        self.assertEqual((row.state, row.body_html, row.attachment_ids.ids, row.liwan_attempts), before)
        self.assertNotIn('Private', repr(facts))
        self.assertNotIn('recipient@example.com', repr(facts))

    def test_stock_outgoing_is_canceled_and_changed_database_identity_refuses(self):
        stock = self.env['mail.mail'].create({'subject': 'stock', 'email_to': 'recipient@example.com'})
        self._hold()
        facts = self._facts()
        self.env['ir.config_parameter'].set_param('database.uuid', TENANT)
        with self.assertRaises(ValidationError):
            self._quarantine(facts)
        self.assertEqual(stock.state, 'outgoing')
        self.env['ir.config_parameter'].set_param('database.uuid', DATABASE)
        self._quarantine(facts)
        self.assertEqual((stock.state, stock.failure_reason), ('cancel', 'stock_mail_blocked'))

    def test_quarantine_requires_actual_offline_superuser_even_with_sudo(self):
        self._queue()
        self._hold()
        facts = self._facts()
        user = new_test_user(self.env, login='notify_restore_operator', groups='base.group_system')
        with self.assertRaises(AccessError):
            self.restore_profile.with_user(user).sudo()._liwan_notify_restore_quarantine(self.binding, facts)
        with patch('odoo.addons.liwan_platform.models.restore_handover.request', True), self.assertRaises(AccessError):
            self._quarantine(facts)

    def test_equal_local_facts_never_prove_authoritative_consumption_or_provider_drain(self):
        self._queue()
        self._hold()
        facts = self._facts()
        with self.assertRaises(ValidationError):
            self.restore_profile._liwan_restore_validate_owner_facts(self.binding, (('notify_mail', facts),))
        self.assertTrue(self.restore_profile.restore_hold)

    def test_terminal_rows_never_dispatch_and_retention_keeps_future_accounting(self):
        future = fields.Datetime.now() + RETENTION + timedelta(days=5)
        row = self._queue(scheduled_date=future)
        self._hold()
        self._quarantine()
        with patch.object(type(self.env['liwan.entitlement.service']), '_liwan_restore_hold_active', return_value=False), \
                self._transport(), patch.object(type(self.env['ir.mail_server']), '_disable_send', return_value=False):
            row.send()
            row._send(smtp_session=MagicMock())
            self.env['mail.mail']._liwan_retry_failed()
        self.assertEqual((row.state, row.failure_type), ('exception', QUARANTINED))
        # Clock travel exercises the real retention selector without changing a
        # protected create_date or requiring any new accounting record.
        later = row.create_date + RETENTION + timedelta(seconds=1)
        with patch.object(fields.Datetime, 'now', return_value=later):
            self.env['mail.mail']._liwan_purge_old()
        self.assertTrue(row.exists())
        with patch.object(fields.Datetime, 'now', return_value=future + timedelta(days=2)):
            self.env['mail.mail']._liwan_purge_old()
        self.assertTrue(row.exists())
        with patch.object(fields.Datetime, 'now', return_value=future + timedelta(days=2)), \
                patch.object(type(self.env['liwan.entitlement.service']), '_liwan_restore_hold_active', return_value=False):
            self.env['mail.mail']._liwan_purge_old()
        self.assertFalse(row.exists())


@tagged('post_install', '-at_install', 'liwan')
class TestNotifyRestoreProviderHolds(DomainFixture, TransactionCase):
    def setUp(self):
        super().setUp()
        self._install_provider()
        self.restore_profile = self.env.ref('liwan_platform.tenant_profile').with_user(SUPERUSER_ID)
        self.binding = RestoreBinding(TENANT, DATABASE, OPERATION, CANDIDATE)
        self.env['ir.config_parameter'].set_param('liwan.control.tenant_id', TENANT)
        self.env['ir.config_parameter'].set_param('database.uuid', DATABASE)
        self.send_service = self.env['liwan.mail.send']
        self.partner = self.env['res.partner'].create({'name': 'Restore provider source'})

    _queue = TestNotifyRestoreHandover._queue
    _hold = TestNotifyRestoreHandover._hold

    def test_domain_cron_and_polling_leave_provider_and_local_state_untouched(self):
        domain = self._verified()
        row = self._queue(state='sent')
        self._hold()
        before = (domain.state, domain.records, domain.last_error, row.liwan_provider_checked_at)
        with patch.object(self.provider, 'check', side_effect=AssertionError('provider check')), \
                patch.object(self.provider, 'fetch_delivery_status', side_effect=AssertionError('provider poll')):
            self.env['liwan.mail.domain']._liwan_cron_verify()
            self.env['mail.mail']._liwan_fetch_delivery_status()
        self.assertEqual((domain.state, domain.records, domain.last_error, row.liwan_provider_checked_at), before)

    def test_direct_domain_work_refuses_before_any_local_or_provider_effect(self):
        domain = self._verified()
        self._hold()
        before = (domain.state, domain.records, domain.provider_domain_id, domain.paused)
        operations = (lambda: domain._liwan_start('other.example', 'info'), domain._liwan_progress,
                      domain._liwan_refresh_records, domain._liwan_check, domain._liwan_recreate_return_path,
                      domain._liwan_remove, domain._liwan_delete, domain._liwan_expire,
                      lambda: domain._liwan_release({}), domain._liwan_resume,
                      self.env['liwan.mail.domain']._liwan_offboard)
        for operation in operations:
            with self.subTest(operation=operation), self.assertRaises(LiwanMailRefused):
                operation()
        self.assertEqual((domain.state, domain.records, domain.provider_domain_id, domain.paused), before)
        self.assertEqual(self.provider.deleted, [])
        self.assertEqual(self.provider.recreated, 0)

    def test_oci_transport_refuses_before_provider_configuration_or_credentials(self):
        self._hold()
        provider = self.env['liwan.mail.domain.provider.oci']
        with patch.object(type(provider), '_liwan_configured', side_effect=AssertionError('credentials inspected')), \
                self.assertRaises(MailProviderError) as caught:
            provider._liwan_call('GET', 'https://provider.invalid/')
        self.assertEqual(caught.exception.status, 403)
