# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The queue schema and its policy: what the database refuses, who reads and writes it in which company, who changes
an agent's status, and what the agent is told."""
import importlib.util
import json
from pathlib import Path

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Command
from odoo.tests import mute_logger, new_test_user, tagged

from .common import AGENT_URL, LINE_NUMBERS, LiwanTelephonyCase, set_feature
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_telephony.models.feature_registry import (
    IVR_FEATURE,
    QUEUES_FEATURE,
)

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.7.0' / 'post-typed_did_destination.py'
BEFORE = '19.0.1.6.0'
SUPERVISOR_PASSWORD = 'telephony_supervisor_pass_123'


def load_migration():
    spec = importlib.util.spec_from_file_location('post_typed_did_destination', MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LiwanTelephonyQueueCase(LiwanTelephonyCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.spare_extension.user_id = cls.phone_user
        cls.queue = cls.env['liwan.telephony.queue'].create({
            'name': 'Support', 'number': '7001',
            'member_ids': [
                Command.create({'extension_id': cls.spare_extension.id, 'position': 2}),
                Command.create({'extension_id': cls.extension.id, 'position': 1}),
            ],
        })
        cls.settings = cls.env['liwan.telephony.settings']._liwan_current()

    def make_branch(self):
        """A branch with one extension and one queue of its own."""
        branch = self.env['res.company'].create({'name': 'Queues branch', 'parent_id': self.company.id})
        extension = self.env['liwan.telephony.extension'].create({'number': '3001', 'company_id': branch.id})
        queue = self.env['liwan.telephony.queue'].create({'name': 'Branch', 'number': '7900', 'company_id': branch.id})
        return branch, extension, queue

    def record_agent(self):
        """Configure the agent and return the list its requests are appended to."""
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: sent.append(
            (method, url, json.loads(payload) if payload else None),
        ) or {'ok': True})
        return sent

    def assert_database_refuses(self, operation):
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'):
            operation()
            self.env.flush_all()


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyQueueSchema(LiwanTelephonyQueueCase):

    def test_a_new_queue_takes_the_declared_and_the_tenant_defaults(self):
        queue = self.queue
        self.assertEqual(
            (queue.strategy, queue.max_wait_seconds, queue.no_answer_retries, queue.max_waiting_callers),
            ('longest_idle', 300, 3, 0),
        )
        self.assertEqual(
            (queue.hold_music, queue.position_announcement, queue.position_announcement_seconds, queue.recording),
            ('default', False, 45, 'policy'),
        )
        self.assertEqual((queue.no_answer_type, queue.active, queue.company_id), ('hangup', True, self.company))
        self.settings.write({
            'queue_default_strategy': 'ring_all', 'queue_default_max_waiting_callers': 12,
            'queue_default_hold_music': 'silence',
        })
        other = self.env['liwan.telephony.queue'].create({'name': 'Sales', 'number': '7002'})
        self.assertEqual(
            (other.strategy, other.max_waiting_callers, other.hold_music), ('ring_all', 12, 'silence'),
        )

    def test_all_strategies_are_company_defaults_without_changing_existing_queues(self):
        Queue = self.env['liwan.telephony.queue']
        for index, strategy in enumerate(('ring_all', 'longest_idle', 'round_robin', 'sequential', 'random', 'fewest_calls')):
            with self.subTest(strategy=strategy):
                self.settings.queue_default_strategy = strategy
                queue = Queue.create({'name': strategy, 'number': str(7100 + index)})
                self.assertEqual(queue.strategy, strategy)
                self.assertEqual(queue._liwan_agent_payload()['strategy'], strategy)
                self.assertEqual(self.queue.strategy, 'longest_idle')

    def test_a_queue_number_is_unique_and_never_an_extension_number(self):
        branch, branch_extension, _branch_queue = self.make_branch()
        Queue = self.env['liwan.telephony.queue']
        Extension = self.env['liwan.telephony.extension']
        self.assert_database_refuses(lambda: Queue.create({'name': 'Twice', 'number': '7001', 'company_id': branch.id}))
        self.assert_database_refuses(lambda: Queue.create({'name': 'Letters', 'number': '70a1'}))
        # An extension of any company, archived or not, holds its number against a queue.
        branch_extension.active = False
        for number in ('1001', '3001'):
            with self.assertRaises(ValidationError):
                Queue.create({'name': 'Taken', 'number': number})
        with self.assertRaises(ValidationError):
            self.queue.write({'number': '1002'})
        # And the other way round.
        self.queue.active = False
        for number in ('7001', '7900'):
            with self.assertRaises(ValidationError):
                Extension.create({'number': number})
        with self.assertRaises(ValidationError):
            self.extension.write({'number': '7001'})

    def test_the_database_holds_the_queue_ranges(self):
        for values in (
            {'name': ' '}, {'name': 'x' * 81},
            {'max_wait_seconds': 9}, {'max_wait_seconds': 7201},
            {'no_answer_retries': -1}, {'no_answer_retries': 21},
            {'max_waiting_callers': -1}, {'max_waiting_callers': 501},
            {'position_announcement_seconds': 14}, {'position_announcement_seconds': 301},
        ):
            with self.subTest(values=values):
                self.assert_database_refuses(lambda values=values: self.queue.write(values))
        self.queue.write({'max_wait_seconds': 10, 'max_waiting_callers': 500, 'position_announcement_seconds': 300})
        self.env.flush_all()

    def test_the_no_answer_destination_names_exactly_the_target_of_its_type(self):
        other = self.env['liwan.telephony.queue'].create({'name': 'Overflow', 'number': '7002'})
        nothing = {
            'no_answer_extension_id': False, 'no_answer_queue_id': False,
            'no_answer_announcement': False, 'no_answer_number': False,
        }
        for destination, values, target in (
            ('extension', {'no_answer_extension_id': self.extension.id}, '1001'),
            ('queue', {'no_answer_queue_id': other.id}, str(other.id)),
            ('announcement', {'no_answer_announcement': 'closed'}, 'closed'),
            ('external', {'no_answer_number': '+966500000077'}, '+966500000077'),
            ('hangup', {}, None),
        ):
            with self.subTest(destination=destination):
                self.queue.write({**nothing, **values, 'no_answer_type': destination})
                self.env.flush_all()
                self.assertEqual(
                    self.queue._liwan_agent_payload()['no_answer'], {'type': destination, 'target': target},
                )
        for values in (
            {'no_answer_type': 'extension'},
            {'no_answer_type': 'queue'},
            {'no_answer_type': 'announcement'},
            {'no_answer_type': 'external'},
            {'no_answer_type': 'hangup', 'no_answer_announcement': 'closed'},
            {'no_answer_type': 'announcement', 'no_answer_announcement': 'closed', 'no_answer_number': '+966500000077'},
            {'no_answer_type': 'external', 'no_answer_number': '0500000000'},
        ):
            with self.subTest(values=values):
                self.assert_database_refuses(lambda values=values: self.queue.write({**nothing, **values}))

    def test_a_member_joins_once_from_position_one_in_the_queues_company(self):
        Member = self.env['liwan.telephony.queue.member']
        self.assert_database_refuses(
            lambda: Member.create({'queue_id': self.queue.id, 'extension_id': self.extension.id, 'position': 3}),
        )
        self.assert_database_refuses(lambda: self.queue.member_ids[:1].write({'position': 0}))
        _branch, branch_extension, branch_queue = self.make_branch()
        with self.assertRaises(ValidationError):
            Member.create({'queue_id': self.queue.id, 'extension_id': branch_extension.id})
        with self.assertRaises(ValidationError):
            Member.create({'queue_id': branch_queue.id, 'extension_id': self.extension.id})

    def test_a_destination_of_another_company_is_refused(self):
        _branch, branch_extension, branch_queue = self.make_branch()
        with self.assertRaises(ValidationError):
            self.queue.write({'no_answer_type': 'extension', 'no_answer_extension_id': branch_extension.id})
        with self.assertRaises(ValidationError):
            self.queue.write({'no_answer_type': 'queue', 'no_answer_queue_id': branch_queue.id})
        with self.assertRaises(ValidationError):
            self.line.number_ids[1].write({'destination_type': 'queue', 'queue_id': branch_queue.id})

    def test_a_line_number_routes_to_the_target_its_type_names(self):
        number = self.line.number_ids[1]
        for values in (
            {'destination_type': 'extension'},
            {'destination_type': 'queue'},
            {'extension_id': self.extension.id},
            {'queue_id': self.queue.id},
            {'destination_type': 'extension', 'queue_id': self.queue.id},
            {'destination_type': 'queue', 'queue_id': self.queue.id, 'extension_id': self.extension.id},
        ):
            with self.subTest(values=values):
                self.assert_database_refuses(lambda values=values: number.write(values))
        number.write({'destination_type': 'queue', 'queue_id': self.queue.id})
        self.assertEqual(self.line._liwan_agent_payload()['routes'], [
            {'did': LINE_NUMBERS[0], 'target_type': 'extension', 'target': '1001', 'follow_business_hours': False},
            {'did': LINE_NUMBERS[1], 'target_type': 'queue', 'target': str(self.queue.id), 'follow_business_hours': False},
        ])
        self.queue.active = False
        self.assertEqual(
            [route['did'] for route in self.line._liwan_agent_payload()['routes']], [LINE_NUMBERS[0]],
        )

    def test_a_targeted_queue_cannot_be_deleted(self):
        number = self.line.number_ids[1]
        number.write({'destination_type': 'queue', 'queue_id': self.queue.id})
        self.assert_database_refuses(self.queue.unlink)
        number.write({'destination_type': False, 'queue_id': False})
        other = self.env['liwan.telephony.queue'].create({
            'name': 'Overflow', 'number': '7002', 'no_answer_type': 'queue', 'no_answer_queue_id': self.queue.id,
        })
        self.assert_database_refuses(self.queue.unlink)
        other.unlink()
        members = self.queue.member_ids
        self.queue.unlink()
        self.assertFalse(members.exists())

    def test_a_routed_extension_cannot_be_deleted_and_an_unrouted_one_leaves_its_queues(self):
        extension = self.env['liwan.telephony.extension'].create({'number': '1009'})
        number = self.line.number_ids[1]
        number.write({'destination_type': 'extension', 'extension_id': extension.id})
        member = self.env['liwan.telephony.queue.member'].create({
            'queue_id': self.queue.id, 'extension_id': extension.id, 'position': 3,
        })
        self.assert_database_refuses(extension.unlink)
        number.write({'destination_type': False, 'extension_id': False})
        extension.with_user(self.manager).unlink()
        self.assertFalse(member.exists())

    def test_an_emergency_number_is_neither_an_extension_nor_a_queue(self):
        for number in ('112', '911', '993', '997', '998', '999'):
            for model, values in (
                ('liwan.telephony.extension', {}),
                ('liwan.telephony.queue', {'name': 'Emergency'}),
            ):
                with self.subTest(model=model, number=number), self.assertRaises(ApiError) as caught:
                    self.env[model].create({**values, 'number': number})
                self.assertEqual((caught.exception.status, caught.exception.field), (422, 'number'))
        for record in (self.extension, self.queue):
            with self.subTest(model=record._name), self.assertRaises(ApiError):
                record.write({'number': '997'})

    def test_a_queue_never_forwards_to_a_number_of_the_tenants_lines(self):
        branch, _branch_extension, _branch_queue = self.make_branch()
        branch_did = '+966500000088'
        self.env['liwan.telephony.line'].create({
            'name': 'Branch trunk', 'company_id': branch.id, 'active': False,
            'number_ids': [Command.create({'number': branch_did})],
        })
        for did in (*LINE_NUMBERS, branch_did):
            with self.subTest(did=did), self.assertRaises(ApiError) as caught:
                self.queue.write({'no_answer_type': 'external', 'no_answer_number': did})
            self.assertEqual((caught.exception.status, caught.exception.field), (422, 'noAnswerDestination'))

    def test_a_line_never_takes_a_number_a_queue_forwards_to(self):
        self.queue.write({'no_answer_type': 'external', 'no_answer_number': '+966500000077'})
        # An archived queue keeps its destination, and may be restored.
        self.queue.active = False
        Number = self.env['liwan.telephony.line.number']
        for operation in (
            lambda: Number.create({'line_id': self.line.id, 'number': '+966500000077'}),
            lambda: self.line.number_ids[1].write({'number': '+966500000077'}),
        ):
            with self.assertRaises(ApiError) as caught:
                operation()
            self.assertEqual((caught.exception.status, caught.exception.field), (422, 'numbers'))

    def test_the_settings_defaults_and_ranges(self):
        settings = self.settings
        self.assertEqual(
            (
                settings.queue_default_strategy, settings.queue_ring_seconds, settings.queue_wrap_up_seconds,
                settings.queue_default_max_waiting_callers, settings.queue_default_hold_music,
                settings.abandoned_threshold_seconds, settings.agent_status_policy,
                settings.agent_auto_unavailable_missed_calls,
            ),
            ('longest_idle', 20, 10, 0, 'default', 5, 'both', 3),
        )
        for name, low, high in (
            ('queue_ring_seconds', 5, 120),
            ('queue_wrap_up_seconds', 0, 600),
            ('queue_default_max_waiting_callers', 0, 500),
            ('abandoned_threshold_seconds', 0, 120),
            ('agent_auto_unavailable_missed_calls', 0, 20),
        ):
            with self.subTest(field=name):
                settings.write({name: low})
                settings.write({name: high})
                self.env.flush_all()
                self.assert_database_refuses(lambda name=name, value=low - 1: settings.write({name: value}))
                self.assert_database_refuses(lambda name=name, value=high + 1: settings.write({name: value}))

    def test_a_break_reason_name_has_a_length(self):
        Reason = self.env['liwan.telephony.break.reason']
        self.assert_database_refuses(lambda: Reason.create({'name': ' '}))
        self.assert_database_refuses(lambda: Reason.create({'name': 'x' * 61}))
        self.assertTrue(Reason.create({'name': 'Prayer'}).active)


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyQueueAccess(LiwanTelephonyQueueCase):

    def test_a_phone_user_reads_and_a_manager_writes(self):
        reason = self.env['liwan.telephony.break.reason'].create({'name': 'Lunch'})
        as_user = self.queue.with_user(self.phone_user)
        self.assertEqual(as_user.name, 'Support')
        self.assertEqual(len(as_user.member_ids.mapped('position')), 2)
        self.assertEqual(reason.with_user(self.phone_user).name, 'Lunch')
        for record, values in ((self.queue, {'name': 'Taken'}), (self.queue.member_ids[:1], {'position': 5}),
                               (reason, {'name': 'Taken'})):
            with self.subTest(model=record._name), self.assertRaises(AccessError):
                record.with_user(self.phone_user).write(values)
            self.assertEqual(record.with_user(self.manager).write(values), True)
        with self.assertRaises(AccessError):
            self.env['liwan.telephony.queue'].with_user(self.phone_user).create({'name': 'Mine', 'number': '7003'})
        with self.assertRaises(AccessError):
            self.queue.with_user(self.outsider).read(['name'])

    def test_another_companys_queue_is_invisible_and_closed_to_writes(self):
        _branch, branch_extension, branch_queue = self.make_branch()
        branch_member = self.env['liwan.telephony.queue.member'].create({
            'queue_id': branch_queue.id, 'extension_id': branch_extension.id,
        })
        for user in (self.manager, self.phone_user):
            with self.subTest(user=user.login):
                self.assertEqual(self.env['liwan.telephony.queue'].with_user(user).search([]), self.queue)
                self.assertNotIn(branch_member, self.env['liwan.telephony.queue.member'].with_user(user).search([]))
                with self.assertRaises(AccessError):
                    branch_queue.with_user(user).read(['name'])
        with self.assertRaises(AccessError):
            branch_queue.with_user(self.manager).write({'name': 'Taken'})

    def test_only_the_status_method_changes_a_status_without_the_manage_capability(self):
        own = self.spare_extension.with_user(self.phone_user)
        for values in (
            {'agent_status': 'available'},
            {'number': '1999'},
            {'user_id': self.manager.id},
            {'active': False},
        ):
            with self.subTest(values=values), self.assertRaises(AccessError):
                own.write(values)
        own._liwan_set_agent_status('available', by_supervisor=False)
        self.assertEqual(self.spare_extension.agent_status, 'available')
        # The mark does not outlive the method.
        with self.assertRaises(AccessError):
            own.write({'agent_status': 'offline'})
        self.extension.with_user(self.manager).write({'user_id': self.manager.id})

    def test_the_machine_identity_writes_a_status_and_nothing_else(self):
        as_events = self.extension.with_user(self.events_user).with_company(self.company)
        as_events.write({
            'agent_status': 'break', 'agent_auto_reason': 'missed_calls',
            'agent_status_changed_at': '2026-11-25 09:00:00',
        })
        self.assertEqual((self.extension.agent_status, self.extension.agent_auto_reason), ('break', 'missed_calls'))
        for values in ({'user_id': False}, {'agent_status': 'offline', 'active': False}):
            with self.subTest(values=values), self.assertRaises(AccessError):
                as_events.write(values)

    def test_the_status_policy_decides_which_side_changes_a_status(self):
        own = self.spare_extension.with_user(self.phone_user)
        supervised = self.spare_extension.with_user(self.manager)
        for policy, agent_allowed, supervisor_allowed in (
            ('both', True, True), ('agent', True, False), ('supervisor', False, True),
        ):
            self.settings.agent_status_policy = policy
            for extension, by_supervisor, allowed in (
                (own, False, agent_allowed), (supervised, True, supervisor_allowed),
            ):
                with self.subTest(policy=policy, by_supervisor=by_supervisor):
                    if allowed:
                        extension._liwan_set_agent_status('available', by_supervisor=by_supervisor)
                    else:
                        with self.assertRaises(ApiError) as caught:
                            extension._liwan_set_agent_status('available', by_supervisor=by_supervisor)
                        self.assertEqual(caught.exception.status, 403)

    def test_a_status_is_changed_by_its_agent_or_a_supervisor_of_its_company(self):
        _branch, branch_extension, _branch_queue = self.make_branch()
        for extension, user, by_supervisor in (
            (self.extension, self.phone_user, False),
            (self.spare_extension, self.phone_user, True),
            (self.spare_extension, self.manager, False),
            (branch_extension, self.manager, True),
            (self.spare_extension, self.outsider, True),
        ):
            with self.subTest(extension=extension.number, user=user.login, by_supervisor=by_supervisor):
                with self.assertRaises(ApiError) as caught:
                    extension.with_user(user)._liwan_set_agent_status('available', by_supervisor=by_supervisor)
                self.assertEqual(caught.exception.status, 403)
                self.assertEqual(extension.agent_status, 'offline')

    def test_a_supervisor_without_manage_changes_a_status_alone(self):
        supervisor = new_test_user(
            self.env, login='telephony_supervisor', password=SUPERVISOR_PASSWORD, name='Supervisor',
            groups='liwan_core.group_employee',
        )
        role = self.env['liwan.access.role'].create({
            'key': 'telephony_supervisor_only', 'name_ar': 'مشرف', 'name_en': 'Supervisor', 'type': 'custom',
            'permission_ids': [Command.set([
                self.env.ref('liwan_telephony.permission_telephony_use').id,
                self.env.ref('liwan_telephony.permission_telephony_supervise').id,
            ])],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(
            supervisor, [{'role_id': role.id, 'company_id': self.company.id}],
        )
        extension = self.extension.with_user(supervisor)
        extension._liwan_set_agent_status('break', by_supervisor=True)
        self.assertEqual(self.extension.agent_status, 'break')
        with self.assertRaises(AccessError):
            extension.write({'user_id': supervisor.id})

    def test_a_break_keeps_its_reason_until_the_agent_returns(self):
        reason = self.env['liwan.telephony.break.reason'].create({'name': 'Lunch'})
        own = self.spare_extension.with_user(self.phone_user)
        self.spare_extension.write({'agent_status': 'break', 'agent_auto_reason': 'missed_calls'})
        own._liwan_set_agent_status('break', reason.with_user(self.phone_user), by_supervisor=False)
        self.assertEqual(
            (self.spare_extension.break_reason_id, self.spare_extension.agent_auto_reason), (reason, False),
        )
        self.assertTrue(self.spare_extension.agent_status_changed_at)
        own._liwan_set_agent_status('available', by_supervisor=False)
        self.assertFalse(self.spare_extension.break_reason_id)
        with self.assertRaises(ApiError) as caught:
            own._liwan_set_agent_status('offline', reason, by_supervisor=False)
        self.assertEqual((caught.exception.status, caught.exception.field), (422, 'breakReasonId'))
        reason.active = False
        with self.assertRaises(ApiError):
            own._liwan_set_agent_status('break', reason, by_supervisor=False)
        self.assert_database_refuses(lambda: self.spare_extension.write({'break_reason_id': reason.id}))


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyQueueAgentPush(LiwanTelephonyQueueCase):

    def test_a_queue_is_pushed_and_deleted_after_the_commit(self):
        sent = self.record_agent()
        self.queue._liwan_queue_agent_push()
        self.queue._liwan_queue_agent_delete(self.queue.id)
        self.assertEqual(sent, [])
        self.env.cr.postcommit.run()
        self.assertEqual(sent, [
            ('PUT', f'{AGENT_URL}/queues/{self.queue.id}', {
                'database': self.env.cr.dbname,
                'company_id': self.company.id,
                'name': 'Support',
                'number': '7001',
                'strategy': 'longest_idle',
                'max_wait_seconds': 300,
                'no_answer_retries': 3,
                'max_waiting_callers': 0,
                'hold_music': 'default',
                'position_announcement': False,
                'wait_time_announcement': False,
                'position_announcement_seconds': 45,
                'callback_enabled': False, 'callback_delay_seconds': 30, 'callback_prompt': None,
                'callback_revision': int(self.queue.callback_revision), 'callback_expires_at': 0,
                'recording': 'policy',
                'no_answer': {'type': 'hangup', 'target': None},
                'members': [{'extension': '1001', 'position': 1}, {'extension': '1002', 'position': 2}],
                'active': True,
            }),
            ('DELETE', f'{AGENT_URL}/queues/{self.queue.id}', None),
        ])

    def test_an_archived_member_is_left_out_of_the_push(self):
        self.extension.active = False
        self.assertEqual(self.queue._liwan_agent_payload()['members'], [{'extension': '1002', 'position': 2}])

    def test_the_queue_settings_and_a_status_change_are_pushed(self):
        sent = self.record_agent()
        self.settings._liwan_queue_agent_config_push()
        self.spare_extension.with_user(self.phone_user)._liwan_set_agent_status('available', by_supervisor=False)
        self.assertEqual(sent, [])
        self.env.cr.postcommit.run()
        self.assertEqual(sent, [
            ('PUT', f'{AGENT_URL}/queues/config', {
                'database': self.env.cr.dbname,
                'ring_seconds': 20,
                'wrap_up_seconds': 10,
                'auto_unavailable_missed_calls': 3,
            }),
            ('PUT', f'{AGENT_URL}/agents/1002/status', {'database': self.env.cr.dbname, 'status': 'available'}),
        ])

    def test_the_resync_sends_the_queue_settings_every_queue_and_every_agent_status_again(self):
        set_feature(self, QUEUES_FEATURE)
        _branch, branch_extension, branch_queue = self.make_branch()
        archived = self.env['liwan.telephony.queue'].create({'name': 'Old', 'number': '7002', 'active': False})
        self.env['liwan.telephony.extension'].create({'number': '1008', 'active': False})
        self.spare_extension.agent_status = 'available'
        sent = self.record_agent()

        self.env['liwan.telephony.cron']._liwan_resync_queues()
        self.assertEqual(sent, [])
        self.env.cr.postcommit.run()

        database = self.env.cr.dbname
        self.assertEqual({method for method, _url, _body in sent}, {'PUT'})
        paths = [url.removeprefix(AGENT_URL) for _method, url, _body in sent]
        ownership = {path: body for path, (_method, _url, body) in zip(paths, sent, strict=True) if path.startswith('/extensions/')}
        self.assertEqual(set(ownership), {'/extensions/1001', '/extensions/1002', '/extensions/1008', '/extensions/3001'})
        self.assertEqual(ownership['/extensions/3001']['company_id'], branch_extension.company_id.id)
        self.assertFalse(ownership['/extensions/1008']['active'])
        queue_paths = [path for path in paths if path.startswith('/queues/')]
        self.assertEqual(queue_paths[0], '/queues/config')
        self.assertCountEqual(queue_paths[1:], [f'/queues/{queue.id}' for queue in (self.queue, archived, branch_queue)])
        statuses = {
            path: body for path, (_method, _url, body) in zip(paths, sent, strict=True)
            if path.startswith('/agents/')
        }
        self.assertEqual(statuses, {
            f'/agents/{number}/status': {'database': database, 'status': status}
            for number, status in (
                (self.extension.number, 'offline'),
                (self.spare_extension.number, 'available'),
                (branch_extension.number, 'offline'),
            )
        })
        self.assertEqual(len(paths), 12)

    def test_without_queues_or_hours_the_resync_still_repairs_all_ownership(self):
        set_feature(self, QUEUES_FEATURE, False)
        archived = self.env['liwan.telephony.extension'].create({'number': '1008', 'active': False})
        sent = self.record_agent()
        self.env['liwan.telephony.cron']._liwan_resync_queues()
        self.env.cr.postcommit.run()
        paths = {url.removeprefix(AGENT_URL): body for _method, url, body in sent}
        self.assertEqual(set(paths), {f'/extensions/{row.number}' for row in (self.extension, self.spare_extension, archived)}
                         | {f'/lines/{self.line.id}'})
        for row in (self.extension, self.spare_extension, archived):
            self.assertEqual(paths[f'/extensions/{row.number}'], {
                'database': self.env.cr.dbname, 'company_id': row.company_id.id, 'active': bool(row.active),
            })
        self.assertEqual(paths[f'/lines/{self.line.id}']['company_id'], self.company.id)

    def follow_business_hours(self):
        """A company schedule, and the first number of the main line following it."""
        hours = self.env['liwan.telephony.business.hours'].create({'closed_type': 'hangup'})
        self.line.number_ids[0].follow_business_hours = True
        return hours

    def test_the_resync_sends_every_line_of_a_company_with_a_schedule_then_the_schedule(self):
        set_feature(self, QUEUES_FEATURE, False)
        set_feature(self, IVR_FEATURE)
        self.env['liwan.telephony.business.hours'].create({'closed_type': 'hangup'})
        other = self.env['liwan.telephony.line'].create({'name': 'Plain trunk', 'kind': 'sip_trunk', 'provider_host': 'sip.plain.test'})
        archived = self.env['liwan.telephony.line'].create({'name': 'Old trunk', 'kind': 'sip_trunk', 'provider_host': 'sip.old.test', 'active': False})
        sent = self.record_agent()
        self.env['liwan.telephony.cron']._liwan_resync_queues()
        self.env.cr.postcommit.run()
        paths = [url.removeprefix(AGENT_URL) for _method, url, _body in sent]
        self.assertEqual(paths[:2], ['/extensions/1001', '/extensions/1002'])
        self.assertCountEqual(paths[2:5], [f'/lines/{line.id}' for line in (self.line, other, archived)])
        self.assertEqual(paths[5:], [f'/routing/hours/{self.company.id}'])
        for _method, _url, body in sent[2:5]:
            self.assertFalse(any(route['follow_business_hours'] for route in body['routes']))

    def test_companies_without_schedules_are_repaired_alongside_scheduled_companies(self):
        set_feature(self, QUEUES_FEATURE, False)
        set_feature(self, IVR_FEATURE)
        branch, branch_extension, _queue = self.make_branch()
        self.env['liwan.telephony.business.hours'].create({'company_id': branch.id, 'closed_type': 'hangup'})
        branch_line = self.env['liwan.telephony.line'].create({'name': 'Branch trunk', 'kind': 'sip_trunk', 'company_id': branch.id})
        sent = self.record_agent()
        self.env['liwan.telephony.cron']._liwan_resync_queues()
        self.env.cr.postcommit.run()
        paths = {url.removeprefix(AGENT_URL): body for _method, url, body in sent}
        self.assertEqual(set(paths), {'/extensions/1001', '/extensions/1002', f'/extensions/{branch_extension.number}',
                                     f'/lines/{self.line.id}', f'/lines/{branch_line.id}', f'/routing/hours/{branch.id}'})
        self.assertEqual(paths[f'/lines/{self.line.id}']['company_id'], self.company.id)
        self.assertEqual(paths[f'/lines/{branch_line.id}']['company_id'], branch.id)
        self.assertEqual(paths[f'/extensions/{branch_extension.number}']['company_id'], branch.id)

    def test_the_resync_sends_a_followed_line_with_its_dependencies_while_the_ivr_feature_is_on(self):
        set_feature(self, QUEUES_FEATURE, False)
        set_feature(self, IVR_FEATURE)
        hours = self.follow_business_hours()
        other = self.env['liwan.telephony.line'].create({'name': 'Plain trunk', 'kind': 'sip_trunk', 'provider_host': 'sip.plain.test'})
        sent = self.record_agent()
        self.env['liwan.telephony.cron']._liwan_resync_queues()
        self.env.cr.postcommit.run()
        paths = [url.removeprefix(AGENT_URL) for _method, url, _body in sent]
        # The followed line sends the schedule as its dependency, so the run does not send it a second time.
        self.assertEqual(paths, [
            f'/extensions/{self.extension.number}', f'/extensions/{self.spare_extension.number}',
            f'/extensions/{self.extension.number}',
            f'/routing/hours/{self.company.id}',
            f'/lines/{self.line.id}',
            f'/lines/{other.id}',
        ])
        self.assertEqual(hours.company_id, self.company)
        self.assertTrue(sent[4][2]['routes'][0]['follow_business_hours'])

    def test_the_resync_tells_the_cell_false_for_a_followed_line_once_the_ivr_feature_is_withdrawn(self):
        set_feature(self, QUEUES_FEATURE, False)
        set_feature(self, IVR_FEATURE)
        self.follow_business_hours()
        set_feature(self, IVR_FEATURE, False)
        sent = self.record_agent()
        self.env['liwan.telephony.cron']._liwan_resync_queues()
        self.env.cr.postcommit.run()
        self.assertEqual([(method, url.removeprefix(AGENT_URL)) for method, url, _body in sent], [
            ('PUT', f'/extensions/{self.extension.number}'), ('PUT', f'/extensions/{self.spare_extension.number}'),
            ('PUT', f'/lines/{self.line.id}'),
            ('PUT', f'/routing/hours/{self.company.id}'),
        ])
        self.assertEqual(
            sent[2][2]['routes'],
            [{'did': LINE_NUMBERS[0], 'target_type': 'extension', 'target': '1001', 'follow_business_hours': False}],
        )

    def test_the_queues_resync_is_the_same_with_a_followed_line(self):
        set_feature(self, QUEUES_FEATURE)
        set_feature(self, IVR_FEATURE, False)
        self.follow_business_hours()
        sent = self.record_agent()
        self.env['liwan.telephony.cron']._liwan_resync_queues()
        self.env.cr.postcommit.run()
        paths = [url.removeprefix(AGENT_URL) for _method, url, _body in sent]
        self.assertEqual(paths[:5], [f'/extensions/{self.extension.number}', f'/extensions/{self.spare_extension.number}',
                                         f'/lines/{self.line.id}', f'/routing/hours/{self.company.id}', '/queues/config'])
        self.assertEqual(len(paths), 8)

    def test_the_resync_is_scheduled(self):
        set_feature(self, QUEUES_FEATURE)
        cron = self.env.ref('liwan_telephony.ir_cron_liwan_telephony_queue_resync')
        self.assertEqual((cron.active, cron.interval_number, cron.interval_type), (True, 1, 'hours'))
        sent = self.record_agent()
        cron.ir_actions_server_id.run()
        self.env.cr.postcommit.run()
        self.assertIn(f'{AGENT_URL}/queues/{self.queue.id}', [url for _method, url, _body in sent])

    def test_a_failed_push_is_a_warning_and_no_agent_means_no_request(self):
        self.queue._liwan_queue_agent_push()
        self.env.cr.postcommit.run()
        self.set_agent()

        def fail(method, url, payload, headers):
            reason = 'agent down'
            raise OSError(reason)

        self.patch_agent(fail)
        self.queue._liwan_queue_agent_push()
        with self.assertLogs('odoo.addons.liwan_telephony.models.agent_client', level='WARNING') as logs:
            self.env.cr.postcommit.run()
        self.assertIn(self.env.cr.dbname, logs.output[-1])


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyDestinationMigration(LiwanTelephonyQueueCase):

    def test_a_routed_number_is_typed_once_and_the_rest_are_left_alone(self):
        routed, unrouted = self.line.number_ids
        queued = self.env['liwan.telephony.line.number'].create({
            'line_id': self.line.id, 'number': '+966500000066',
            'destination_type': 'queue', 'queue_id': self.queue.id,
        })
        self.env.flush_all()
        # The old rows carried the extension and no type; the CHECK that now forbids that is added after them.
        self.env.cr.execute(
            'ALTER TABLE liwan_telephony_line_number '
            'DROP CONSTRAINT liwan_telephony_line_number_destination_target',
        )
        self.env.cr.execute(
            'UPDATE liwan_telephony_line_number SET destination_type = NULL WHERE id = %s', [routed.id],
        )
        self.env.invalidate_all()

        for _run in range(2):
            load_migration().migrate(self.env.cr, BEFORE)
            self.env.flush_all()
            self.assertEqual(
                [row.destination_type for row in (routed, unrouted, queued)], ['extension', False, 'queue'],
            )
