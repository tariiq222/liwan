# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The report and monitoring settings, the remote ranges of a line, the missed queue offers and the live listening
trail: what the database refuses, and who reads which row in which company."""
from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command
from odoo.tests import mute_logger, tagged

from .common import LiwanTelephonyCase, set_feature
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    MONITORING_FEATURE,
    QUEUES_FEATURE,
)

OFFERED_AT = '2026-12-31 09:00:00'


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyWaveOneSchema(LiwanTelephonyCase):

    def setUp(self):
        super().setUp()
        for key in (EVENTS_FEATURE, QUEUES_FEATURE, MONITORING_FEATURE):
            set_feature(self, key)

    def monitor_role(self, company):
        """A custom role of ``company``: the phone, supervision and live listening, without the whole call log."""
        permissions = self.env['liwan.access.permission'].search([
            ('key', 'in', ['telephony.use', 'telephony.supervise', 'telephony.calls.monitor']),
        ])
        return self.env['liwan.access.role'].with_company(company).create({
            'key': f'telephony_live_monitor_{company.id}', 'name_ar': 'مستمع مباشر', 'name_en': 'Live monitor',
            'type': 'custom', 'permission_ids': [Command.set(permissions.ids)],
        })

    def new_monitor(self, login):
        """A monitor of the main company, where they hold nothing else."""
        user = self.new_telephony_user(login, self.company, self.company)
        self.assign_roles(user, (self.monitor_role(self.company), self.company))
        return user

    def new_queue(self, company, number='6500'):
        return self.env['liwan.telephony.queue'].create({
            'name': f'Queue {number}', 'number': number, 'company_id': company.id,
        })

    def new_extension(self, company, number, user):
        return self.env['liwan.telephony.extension'].create({
            'number': number, 'company_id': company.id, 'user_id': user.id,
        })

    def live_call(self, company, linkedid, user, queue, **values):
        return self.create_call_in(
            company, linkedid, user, **{'state': 'answered', 'queue_id': queue.id, 'ended_at': False, **values},
        )

    def visible(self, records, user, company):
        """The rows of ``records`` that ``user`` reads while working in ``company``."""
        model = self.env[records._name].with_user(user).with_company(company)
        return model.search([('id', 'in', records.ids)]).with_env(self.env)

    # ---- the settings ----

    def test_settings_row_holds_the_declared_defaults(self):
        settings = self.env['liwan.telephony.settings']._liwan_current()
        self.env.cr.execute(
            'SELECT report_handle_time_mode, report_export_policy, monitor_agent_notice'
            ' FROM liwan_telephony_settings WHERE id = %s', [settings.id],
        )
        self.assertEqual(self.env.cr.fetchall(), [('talk_plus_wrap_up', 'manager', 'none')])

    def test_what_opens_calls_to_more_people_needs_the_customer_approval(self):
        approval = self.env['liwan.telephony.settings']._liwan_approval_fields
        self.assertLessEqual({'report_export_policy', 'monitor_agent_notice'}, approval)
        self.assertNotIn('report_handle_time_mode', approval)

    # ---- the remote ranges ----

    def test_a_range_follows_its_line(self):
        company = self.new_company('Ranges company')
        line = self.env['liwan.telephony.line'].create({
            'name': 'UCM', 'kind': 'sip_trunk', 'company_id': company.id,
            'remote_range_ids': [Command.create({'first': '101', 'last': '154'}), Command.create({'first': '222', 'last': '222'})],
        })
        ranges = line.remote_range_ids
        self.assertEqual(ranges.mapped('first'), ['101', '222'])
        self.assertEqual(ranges.company_id, company)
        line.unlink()
        self.assertFalse(ranges.exists())

    def test_database_refuses_malformed_ranges(self):
        Range = self.env['liwan.telephony.line.remote.range']
        Range.create({'line_id': self.line.id, 'first': '101', 'last': '154'})
        for first, last in (
            ('99', '101'), ('154', '101'), ('1000000', '1000001'), ('1', '5'), ('10a', '10b'), ('101', '110'),
        ):
            with (
                self.subTest(first=first, last=last), self.assertRaises(IntegrityError), self.env.cr.savepoint(),
                mute_logger('odoo.sql_db'),
            ):
                Range.create({'line_id': self.line.id, 'first': first, 'last': last})

    # ---- the live calls ----

    def test_monitor_holder_reads_only_live_queue_calls(self):
        monitor, queue = self.new_monitor('telephony_live_monitor'), self.new_queue(self.company)
        live = self.live_call(self.company, '1767000000.1', self.manager, queue)
        ended = self.create_call_in(self.company, '1767000000.2', self.manager, queue_id=queue.id)
        ringing = self.live_call(self.company, '1767000000.3', self.manager, queue, state='ringing')
        direct = self.create_call_in(self.company, '1767000000.4', self.manager, state='answered', ended_at=False)
        calls = live | ended | ringing | direct
        self.assertEqual(self.visible(calls, monitor, self.company), live)
        live.with_user(monitor).check_access('read')
        live.state = 'ended'
        self.env.flush_all()
        self.assertFalse(self.visible(calls, monitor, self.company))
        with self.assertRaises(AccessError):
            live.with_user(monitor).check_access('read')

    def test_monitor_elsewhere_opens_no_live_call_here(self):
        company = self.new_company('Monitored elsewhere')
        caller = self.new_telephony_user('telephony_monitor_elsewhere', company, self.company, company)
        colleague = self.new_telephony_user('telephony_monitored_colleague', company, company)
        self.assign_roles(
            caller, (self.monitor_role(self.company), self.company), (self.env.ref('liwan_core.role_employee'), company),
        )
        live = self.live_call(company, '1767000001.1', colleague, self.new_queue(company))
        self.assertFalse(self.visible(live, caller, company))
        self.assign_roles(caller, (self.monitor_role(company), company))
        self.assertEqual(self.visible(live, caller, company), live)

    def test_read_all_elsewhere_plus_monitor_here_hides_ended_calls(self):
        company, caller, colleague = self.two_company_reader('telephony_monitor_here')
        self.assign_roles(caller, (self.monitor_role(company), company))
        queue = self.new_queue(company)
        live = self.live_call(company, '1767000002.1', colleague, queue)
        ended = self.create_call_in(company, '1767000002.2', colleague, queue_id=queue.id)
        self.assertEqual(self.visible(live | ended, caller, company), live)

    def test_closed_monitoring_closes_the_live_read(self):
        monitor, queue = self.new_monitor('telephony_closed_monitor'), self.new_queue(self.company)
        live = self.live_call(self.company, '1767000003.1', self.manager, queue)
        own = self.live_call(self.company, '1767000003.2', monitor, queue)
        self.assertEqual(self.visible(live | own, monitor, self.company), live | own)
        for key in (MONITORING_FEATURE, QUEUES_FEATURE):
            with self.subTest(key=key):
                set_feature(self, key, False)
                self.assertEqual(self.visible(live | own, monitor, self.company), own)
                set_feature(self, key)

    # ---- the missed offers ----

    def new_offer(self, queue, extension):
        return self.env['liwan.telephony.queue.offer'].create({
            'queue_id': queue.id, 'extension_id': extension.id, 'user_id': extension.user_id.id,
            'occurred_at': OFFERED_AT, 'company_id': queue.company_id.id,
        })

    def test_offer_rows_follow_the_call_read_scope(self):
        queue = self.new_queue(self.company)
        self.spare_extension.user_id = self.phone_user
        own, other = self.new_offer(queue, self.spare_extension), self.new_offer(queue, self.extension)
        self.assertEqual(self.visible(own | other, self.phone_user, self.company), own)
        self.assertEqual(self.visible(own | other, self.manager, self.company), own | other)
        with self.assertRaises(AccessError):
            self.visible(own | other, self.outsider, self.company)

    def test_only_the_events_identity_writes_an_offer(self):
        queue = self.new_queue(self.company)
        values = {
            'queue_id': queue.id, 'extension_id': self.extension.id, 'user_id': self.manager.id, 'occurred_at': OFFERED_AT,
        }
        Offer = self.env['liwan.telephony.queue.offer']
        with self.assertRaises(AccessError):
            Offer.with_user(self.manager).create(values)
        offer = Offer.with_user(self.events_user).create(values)
        self.assertEqual(offer.company_id, self.company)
        with self.assertRaises(AccessError):
            offer.write({'user_id': False})

    def test_read_all_elsewhere_hides_this_company_offers(self):
        company, caller, colleague = self.two_company_reader('telephony_offer_reader')
        queue = self.new_queue(company)
        own = self.new_offer(queue, self.new_extension(company, '1003', caller))
        other = self.new_offer(queue, self.new_extension(company, '1004', colleague))
        self.assertEqual(self.visible(own | other, caller, company), own)
        self.assign_roles(caller, (self.env.ref('liwan_telephony.role_telephony_manager'), company))
        self.assertEqual(self.visible(own | other, caller, company), own | other)

    # ---- the trail of who listened ----

    def record_monitor(self, call, extension, listener):
        monitors = self.env['liwan.telephony.call.monitor'].with_user(listener).with_company(call.company_id)
        return monitors._liwan_record_monitor(call, extension).with_env(self.env)

    def test_monitor_trail_is_append_only(self):
        monitor = self.new_monitor('telephony_trail_monitor')
        live = self.live_call(self.company, '1767000004.1', self.manager, self.new_queue(self.company))
        row = self.record_monitor(live, self.extension, monitor)
        self.assertEqual(
            (row.call_id, row.user_id, row.extension_id, row.company_id),
            (live, monitor, self.extension, self.company),
        )
        self.assertTrue(row.requested_at)
        # Neither a person nor an elevated environment writes, rewrites or removes an entry outside the monitor route.
        for entry in (row, row.with_user(monitor)):
            with self.assertRaises(AccessError):
                entry.create({'call_id': live.id, 'user_id': monitor.id, 'extension_id': self.extension.id})
            with self.assertRaises(AccessError):
                entry.write({'requested_at': fields.Datetime.now()})
            with self.assertRaises(AccessError):
                entry.unlink()

    def test_only_a_monitor_writes_the_trail(self):
        live = self.live_call(self.company, '1767000005.1', self.manager, self.new_queue(self.company))
        with self.assertRaises(AccessError):
            self.record_monitor(live, self.extension, self.phone_user)

    def test_the_trail_refuses_an_extension_of_another_company(self):
        other = self.new_company('Another company')
        foreign = self.new_extension(other, '1003', self.new_telephony_user('telephony_foreign_agent', other, other))
        live = self.live_call(self.company, '1767000008.1', self.manager, self.new_queue(self.company))
        # Elevated, so no record rule refuses it first: the model's own company check does.
        with self.assertRaisesRegex(UserError, 'company inconsistencies'):
            self.env['liwan.telephony.call.monitor']._liwan_record_monitor(live, foreign)

    def test_agent_reads_only_monitor_rows_of_own_extension(self):
        queue = self.new_queue(self.company)
        self.spare_extension.user_id = self.phone_user
        own = self.record_monitor(
            self.live_call(self.company, '1767000006.1', self.phone_user, queue), self.spare_extension, self.manager,
        )
        other = self.record_monitor(
            self.live_call(self.company, '1767000006.2', self.manager, queue), self.extension, self.manager,
        )
        self.assertEqual(self.visible(own | other, self.phone_user, self.company), own)
        monitor = self.new_monitor('telephony_trail_reader')
        for reader in (self.manager, monitor):
            self.assertEqual(self.visible(own | other, reader, self.company), own | other)

    def test_the_trail_stays_with_the_person_who_was_monitored(self):
        """Giving the extension to someone else moves no entry: the new owner never learns who listened to the old one."""
        self.spare_extension.user_id = self.phone_user
        live = self.live_call(self.company, '1767000009.1', self.phone_user, self.new_queue(self.company))
        row = self.record_monitor(live, self.spare_extension, self.manager)
        successor = self.new_telephony_user('telephony_extension_successor', self.company, self.company)
        self.assign_roles(successor, (self.env.ref('liwan_core.role_employee'), self.company))
        self.spare_extension.user_id = successor
        self.env.flush_all()
        self.assertEqual(self.visible(row, self.phone_user, self.company), row)
        self.assertFalse(self.visible(row, successor, self.company))
        self.assertEqual(row.agent_user_id, self.phone_user)

    def test_an_extension_of_nobody_is_not_monitored(self):
        self.assertFalse(self.spare_extension.user_id)
        live = self.live_call(self.company, '1767000010.1', self.manager, self.new_queue(self.company))
        with self.assertRaises(ApiError) as refused:
            self.record_monitor(live, self.spare_extension, self.manager)
        self.assertEqual((refused.exception.status, refused.exception.code), (422, 'invalid'))
        self.assertFalse(self.env['liwan.telephony.call.monitor'].search([('call_id', '=', live.id)]))

    def test_monitor_elsewhere_writes_and_reads_no_trail_here(self):
        company = self.new_company('Trail of another company')
        caller = self.new_telephony_user('telephony_monitor_abroad', company, self.company, company)
        colleague = self.new_telephony_user('telephony_abroad_colleague', company, company)
        listener = self.new_telephony_user('telephony_abroad_listener', company, company)
        role = self.monitor_role(company)
        self.assign_roles(
            caller, (self.monitor_role(self.company), self.company), (self.env.ref('liwan_core.role_employee'), company),
        )
        self.assign_roles(listener, (role, company))
        extension = self.new_extension(company, '1004', colleague)
        live = self.live_call(company, '1767000011.1', colleague, self.new_queue(company))
        row = self.record_monitor(live, extension, listener)
        self.assertFalse(self.visible(row, caller, company))
        with self.assertRaises(AccessError):
            self.record_monitor(live, extension, caller)
        # The same caller and call pass once the capability is held here, so its absence is what refused them.
        self.assign_roles(caller, (role, company))
        own = self.record_monitor(live, extension, caller)
        self.assertEqual(self.visible(row | own, caller, company), row | own)

    def test_monitor_or_manage_elsewhere_hides_this_company_trail(self):
        company, caller, colleague = self.two_company_reader('telephony_trail_elsewhere')
        listener = self.new_telephony_user('telephony_trail_listener', company, company)
        self.assign_roles(listener, (self.monitor_role(company), company))
        queue = self.new_queue(company)
        own = self.record_monitor(
            self.live_call(company, '1767000007.1', caller, queue), self.new_extension(company, '1003', caller), listener,
        )
        other = self.record_monitor(
            self.live_call(company, '1767000007.2', colleague, queue), self.new_extension(company, '1004', colleague),
            listener,
        )
        self.assertEqual(self.visible(own | other, caller, company), own)
        self.assign_roles(caller, (self.env.ref('liwan_telephony.role_telephony_manager'), company))
        self.assertEqual(self.visible(own | other, caller, company), own | other)
