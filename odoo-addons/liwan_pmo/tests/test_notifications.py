# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from unittest.mock import patch

from psycopg2.errors import DivisionByZero

from odoo import fields
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_pmo.models.notification_types import readable_active_task_ids
from odoo.addons.liwan_pmo.serializers.notification import notification_text
from odoo.addons.liwan_pmo.tests.common import LiwanPmoCase

DEADLINE_LOGGER = 'odoo.addons.liwan_pmo.models.task_notifications'


@tagged('post_install', '-at_install', 'liwan')
class TestTaskNotifications(LiwanPmoCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        cls.project.write({'company_id': company.id})
        cls.task_overdue.write({'company_id': company.id})
        cls.task_done.write({'company_id': company.id})
        cls.task_other.write({'company_id': company.id})
        cls.employee.write({'company_id': company.id})
        cls.manager.write({'company_id': company.id})
        cls.other = new_test_user(
            cls.env, login='api_nora', password='api_nora_pass_123', name='Nora',
            groups='liwan_core.group_employee',
        )
        cls.other.write({'company_id': company.id})
        cls.env['mail.notification'].sudo().search([
            ('mail_message_id.liwan_notification', '=', True),
        ]).unlink()

    def test_notification_text_keeps_line_breaks_and_drops_markers(self):
        self.assertEqual(notification_text('<p><strong>@Sara</strong> look</p><p>line 2<br/>line 3 &amp; more</p>'), '@Sara look\nline 2\nline 3 & more')
        self.assertEqual(notification_text(''), '')

    def test_pmo_registers_its_notification_kinds(self):
        registry = self.env['liwan.notify.registry']
        types = registry._liwan_notification_type_map()
        pmo = [kind for kind, item in types.items() if item['owner'] == 'liwan_pmo']
        self.assertEqual(pmo, ['assignment', 'comment', 'mention', 'deadline', 'completion_requested', 'completion_accepted', 'overdue_digest', 'charter_review', 'charter_approved', 'charter_returned', 'change_review', 'change_approved', 'change_rejected'])
        self.assertEqual({types[kind]['feature_key'] for kind in pmo}, {'pmo.enabled', 'pmo.change_control'})
        self.assertEqual({types[kind]['model'] for kind in pmo[:6]}, {'project.task'})
        self.assertEqual(types['overdue_digest']['model'], 'res.company')
        # Other installed applications may contribute too: pmo's own values are included.
        self.assertIn('overdue_digest', registry._liwan_notify_live_kinds())
        self.assertIn('pmo.enabled', registry._liwan_notify_feature_keys())
        self.assertLessEqual(set(pmo), set(self.env['mail.message']._fields['liwan_notification_kind'].get_values(self.env)))

    def test_delivery_keys_keep_their_pre_split_format(self):
        Message = self.env['mail.message'].sudo()
        Task = self.env['project.task']
        now = fields.Datetime.now()
        task = Task.create({
            'name': 'Key format', 'project_id': self.project.id, 'company_id': self.env.company.id,
            'user_ids': [(4, self.other.id)], 'date_deadline': now + timedelta(hours=6),
        })
        Task._liwan_run_deadline_notifications(now=now)
        Task._liwan_run_deadline_notifications(now=now)
        deadline = fields.Datetime.to_string(task.date_deadline)
        self.assertEqual(
            Message.search([('liwan_notification_kind', '=', 'deadline'), ('liwan_task_id', '=', task.id)]).mapped('liwan_notification_key'),
            [f'deadline:{task.id}:{self.other.partner_id.id}:{deadline}'],
        )
        key = f'overdue_digest:{self.env.company.id}:{self.manager.partner_id.id}:2026-01-02'
        for _attempt in range(2):
            Task._liwan_create_digest_notification(
                company=self.env.company, partner=self.manager.partner_id, body='1 overdue tasks',
                key=key, overdue_count=1, local_date='2026-01-02',
            )
        self.assertEqual(Message.search_count([('liwan_notification_key', '=', key)]), 1)

    def test_assignment_is_recipient_owned_and_actor_is_excluded(self):
        task = self.env['project.task'].with_user(self.manager).create({
            'name': 'Notify Nora', 'project_id': self.project.id,
            'user_ids': [(4, self.other.id)],
        })
        self.authenticate(self.other.login, 'api_nora_pass_123')
        response = self.api('GET', '/api/v1/notifications')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(any(item['kind'] == 'assignment' and item['task_id'] == task.id for item in body['items']))
        self.authenticate(self.manager.login, 'api_mgr_pass_123')
        self.assertEqual(self.api('GET', '/api/v1/notifications').json()['total'], 0)

    def test_comment_row_is_inbox_only(self):
        task = self.env['project.task'].create({
            'name': 'Notify comment', 'project_id': self.project.id, 'company_id': self.env.company.id,
            'user_ids': [(4, self.other.id)],
        })
        task.message_post(body='A useful comment', message_type='comment', subtype_xmlid='mail.mt_comment')
        self.authenticate(self.other.login, 'api_nora_pass_123')
        response = self.api('GET', '/api/v1/notifications')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(any(item['kind'] == 'comment' and 'useful' in item['body'] for item in response.json()['items']))
        markers = self.env['mail.notification'].sudo().search([
            ('mail_message_id.liwan_notification_kind', '=', 'comment'),
            ('mail_message_id.liwan_task_id', '=', task.id),
        ])
        self.assertTrue(markers)
        self.assertTrue(all(row.notification_type == 'inbox' and not row.mail_mail_id for row in markers))

    def test_mention_notifies_once_and_only_when_the_token_is_written(self):
        task = self.env['project.task'].create({
            'name': 'Notify mention', 'project_id': self.project.id, 'company_id': self.env.company.id,
            'user_ids': [(4, self.other.id), (4, self.employee.id)],
        })
        self.authenticate(self.employee.login, 'api_emp_pass_123')
        url = f'/api/v1/tasks/{task.id}/comments'
        self.assertEqual(self.api('POST', url, {'body': 'no token here', 'mentions': [self.manager.id]}).status_code, 201)
        self.assertEqual(self.api('POST', url, {
            'body': f'@{self.other.name} and @{self.manager.name} look', 'mentions': [self.other.id, self.manager.id],
        }).status_code, 201)
        kinds = lambda user: sorted(self.env['mail.notification'].sudo().search([  # noqa: E731
            ('res_partner_id', '=', user.partner_id.id), ('mail_message_id.liwan_task_id', '=', task.id),
            ('mail_message_id.liwan_notification_kind', 'in', ('comment', 'mention')),
        ]).mapped('mail_message_id.liwan_notification_kind'))
        self.assertEqual(kinds(self.other), ['comment', 'mention'], 'assignee: plain comment, then one mention row')
        self.assertEqual(kinds(self.manager), ['mention'], 'a declared mention without its token notifies nobody')
        self.authenticate(self.manager.login, 'api_mgr_pass_123')
        items = self.api('GET', '/api/v1/notifications').json()['items']
        mention = next(item for item in items if item['kind'] == 'mention' and item['task_id'] == task.id)
        self.assertEqual(mention['body'], f'@{self.other.name} and @{self.manager.name} look', 'a mention token is shown without markdown markers')
        self.assertNotIn('*', mention['body'])

    def test_read_is_idempotent_and_other_recipient_gets_404(self):
        task = self.env['project.task'].with_user(self.manager).create({
            'name': 'Read notification', 'project_id': self.project.id,
            'user_ids': [(4, self.other.id)],
        })
        notification = self.env['mail.notification'].sudo().search([
            ('mail_message_id.liwan_task_id', '=', task.id),
            ('res_partner_id', '=', self.other.partner_id.id),
        ], limit=1)
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('POST', f'/api/v1/notifications/{notification.id}/read', {}).status_code, 404)
        self.authenticate(self.other.login, 'api_nora_pass_123')
        first = self.api('POST', f'/api/v1/notifications/{notification.id}/read', {}).json()
        second = self.api('POST', f'/api/v1/notifications/{notification.id}/read', {}).json()
        self.assertEqual(first, {'updated': 1})
        self.assertEqual(second, {'updated': 0})

    def test_unregistered_kind_on_a_readable_task_is_hidden_everywhere(self):
        task = self.env['project.task'].with_user(self.manager).create({
            'name': 'Ghost kind', 'project_id': self.project.id,
            'user_ids': [(4, self.other.id)],
        })
        self.env.flush_all()
        row = self.env['mail.notification'].sudo().search([
            ('mail_message_id.liwan_task_id', '=', task.id),
            ('res_partner_id', '=', self.other.partner_id.id),
            ('mail_message_id.liwan_notification', '=', True),
        ], limit=1)
        self.authenticate(self.other.login, 'api_nora_pass_123')
        before = self.api('GET', '/api/v1/notifications').json()
        self.assertIn(row.id, [item['id'] for item in before['items']])
        # A kind no application registers can only arrive through the database.
        self.env.cr.execute(
            'UPDATE mail_message SET liwan_notification_kind = %s WHERE id = %s',
            ('unregistered_kind', row.mail_message_id.id),
        )
        self.env.invalidate_all()
        response = self.api('GET', '/api/v1/notifications')
        self.assertEqual(response.status_code, 200)
        after = response.json()
        self.assertNotIn(row.id, [item['id'] for item in after['items']])
        self.assertEqual(after['total'], before['total'] - 1)
        self.assertEqual(after['unread_count'], before['unread_count'] - 1)
        self.assertEqual(self.api('POST', f'/api/v1/notifications/{row.id}/read', {}).status_code, 404)

    def test_revoked_task_is_removed_from_rows_and_counts(self):
        task = self.env['project.task'].with_user(self.manager).create({
            'name': 'Revoke notification', 'project_id': self.project.id,
            'user_ids': [(4, self.other.id)],
        })
        self.env.flush_all()
        self.authenticate(self.other.login, 'api_nora_pass_123')
        self.assertGreater(self.api('GET', '/api/v1/notifications').json()['total'], 0)
        task.write({'active': False})
        self.assertEqual(self.api('GET', '/api/v1/notifications').json(), {'items': [], 'total': 0, 'unread_count': 0})

    def test_deadline_reminder_deduplicates_exact_utc_deadline(self):
        now = fields.Datetime.now()
        task = self.env['project.task'].create({
            'name': 'Reminder', 'project_id': self.project.id, 'company_id': self.env.company.id,
            'user_ids': [(4, self.other.id)],
            'date_deadline': now + timedelta(hours=6),
        })
        self.env['project.task']._liwan_run_deadline_notifications(now=now)
        self.env['project.task']._liwan_run_deadline_notifications(now=now)
        reminders = self.env['mail.message'].sudo().search([
            ('liwan_notification_kind', '=', 'deadline'), ('liwan_task_id', '=', task.id),
        ])
        self.assertEqual(len(reminders), 1)
        task.write({'date_deadline': now + timedelta(hours=7)})
        self.env['project.task']._liwan_run_deadline_notifications(now=now)
        self.assertEqual(self.env['mail.message'].sudo().search_count([
            ('liwan_notification_kind', '=', 'deadline'), ('liwan_task_id', '=', task.id),
        ]), 2)

    def test_deadline_cron_is_hourly_and_enabled(self):
        cron = self.env.ref('liwan_pmo.ir_cron_liwan_deadline_notifications')
        self.assertTrue(cron.active)
        self.assertEqual(cron.interval_number, 1)
        self.assertEqual(cron.interval_type, 'hours')

    def test_one_company_failure_does_not_stop_the_others(self):
        now = fields.Datetime.now()
        branch = self.env['res.company'].create({'name': 'Cron branch'})
        settings = self.env['liwan.pmo.settings'].with_company(branch)
        for key, value in (('deadline_reminders_enabled', True), ('overdue_digest_enabled', False)):
            settings._params().set_param(settings._company_key(f'liwan_pmo.{key}'), value)
        recipient = new_test_user(
            self.env, login='api_cron_branch', password='api_cron_pass_123', name='Huda',
            groups='liwan_core.group_employee', company_id=branch.id, company_ids=[(6, 0, [branch.id])],
        )
        project = self.env['project.project'].create({'name': 'Cron branch project', 'company_id': branch.id})
        task = self.env['project.task'].create({
            'name': 'Branch due soon', 'project_id': project.id, 'company_id': branch.id,
            'user_ids': [(4, recipient.id)], 'date_deadline': now + timedelta(hours=6),
        })
        Task = type(self.env['project.task'])
        run_company = Task._liwan_run_deadline_notifications_for_company
        failing = self.env.company
        marker = 'liwan_pmo.cron_failure_marker'

        def one_company_fails(model, when):
            if model.env.company == failing:
                # A row written and then a real failed statement: only the savepoint rolls the
                # broken transaction back, so the loop can still reach the companies after this one.
                model.env['ir.config_parameter'].sudo().create({'key': marker, 'value': '1'})
                model.env.cr.execute('SELECT 1/0')
            return run_company(model, when)

        self.patch(Task, '_liwan_run_deadline_notifications_for_company', one_company_fails)
        with self.assertLogs(DEADLINE_LOGGER, 'ERROR') as logs:
            self.assertTrue(self.env['project.task']._liwan_run_deadline_notifications(now=now))
        self.assertEqual([record.getMessage() for record in logs.records], [
            'PMO deadline notifications failed for company %s' % failing.id,
        ])
        self.assertIs(logs.records[0].exc_info[0], DivisionByZero)
        reminders = self.env['mail.message'].sudo().search([
            ('liwan_notification_kind', '=', 'deadline'), ('liwan_task_id', '=', task.id),
        ])
        self.assertEqual(len(reminders), 1)
        self.assertFalse(self.env['ir.config_parameter'].sudo().search_count([('key', '=', marker)]))

    def test_a_run_where_every_company_fails_raises_for_the_cron(self):
        now = fields.Datetime.now()
        Task = type(self.env['project.task'])

        def always_fails(model, when):
            model.env.cr.execute('SELECT 1/0')

        def failed_run():
            """A run in which every company fails re-raises the last database error and logs one line per company."""
            with self.assertRaises(DivisionByZero) as raised, self.assertLogs(DEADLINE_LOGGER, 'ERROR') as logs:
                self.env['project.task']._liwan_run_deadline_notifications(now=now)
            self.assertIs(type(raised.exception), DivisionByZero)
            self.assertEqual(str(raised.exception), 'division by zero\n')
            return [record.getMessage() for record in logs.records]

        self.patch(Task, '_liwan_run_deadline_notifications_for_company', always_fails)
        # Several companies: every one fails, so the run fails.
        self.env['res.company'].create({'name': 'Cron second branch'})
        companies = self.env['res.company'].search([], order='id')
        self.assertGreater(len(companies), 1)
        self.assertEqual(failed_run(), [
            'PMO deadline notifications failed for company %s' % company.id for company in companies
        ])
        # A single-company tenant: its only company fails, so the run fails too.
        only = self.env.company
        Company = type(self.env['res.company'])
        company_search = Company.search
        self.patch(Company, 'search', lambda model, domain, *args, **kwargs: only if domain == [] else company_search(model, domain, *args, **kwargs))
        self.assertEqual(failed_run(), ['PMO deadline notifications failed for company %s' % only.id])

    def test_unread_filter_selects_requested_state_and_keeps_global_count(self):
        tasks = [self.env['project.task'].with_user(self.manager).create({
            'name': f'Filter notification {index}', 'project_id': self.project.id,
            'user_ids': [(4, self.other.id)],
        }) for index in (1, 2)]
        rows = self.env['mail.notification'].sudo().search([
            ('mail_message_id.liwan_task_id', 'in', [task.id for task in tasks]),
            ('res_partner_id', '=', self.other.partner_id.id),
            ('mail_message_id.liwan_notification', '=', True),
        ], order='id asc')
        self.assertEqual(len(rows), 2)
        self.authenticate(self.other.login, 'api_nora_pass_123')
        self.assertEqual(self.api('POST', f'/api/v1/notifications/{rows[0].id}/read', {}).json(), {'updated': 1})
        unread = self.api('GET', '/api/v1/notifications?unread=true&limit=1').json()
        self.assertEqual(unread['total'], 1)
        self.assertEqual(unread['unread_count'], 1)
        self.assertTrue(all(not item['is_read'] for item in unread['items']))
        read = self.api('GET', '/api/v1/notifications?unread=false').json()
        self.assertEqual(read['total'], 1)
        self.assertEqual(read['unread_count'], 1)
        self.assertTrue(all(item['is_read'] for item in read['items']))

    def test_live_task_access_revocation_hides_rows_counts_and_read(self):
        private = self.env['project.project'].create({
            'name': 'Live revoke', 'privacy_visibility': 'followers', 'company_id': self.env.company.id,
        })
        task = self.env['project.task'].create({
            'name': 'Revoked live task', 'project_id': private.id,
            'company_id': self.env.company.id, 'user_ids': [(4, self.other.id)],
        })
        private.message_subscribe(partner_ids=[self.other.partner_id.id])
        row = self.env['mail.notification'].sudo().search([
            ('mail_message_id.liwan_task_id', '=', task.id),
            ('res_partner_id', '=', self.other.partner_id.id),
            ('mail_message_id.liwan_notification', '=', True),
        ], limit=1)
        self.authenticate(self.other.login, 'api_nora_pass_123')
        self.assertEqual(self.api('POST', f'/api/v1/notifications/{row.id}/read', {}).status_code, 200)
        self.assertGreater(self.api('GET', '/api/v1/notifications').json()['total'], 0)
        private.message_unsubscribe(partner_ids=[self.other.partner_id.id])
        task.write({'user_ids': [(6, 0, [])]})
        response = self.api('GET', '/api/v1/notifications')
        self.assertEqual(response.json(), {'items': [], 'total': 0, 'unread_count': 0})
        self.assertEqual(self.api('POST', f'/api/v1/notifications/{row.id}/read', {}).status_code, 404)

    def test_read_all_is_recipient_scoped_and_idempotent(self):
        task = self.env['project.task'].create({
            'name': 'Read all isolation', 'project_id': self.project.id, 'company_id': self.env.company.id,
            'user_ids': [(4, self.other.id)],
        })
        task._liwan_create_notification(kind='assignment', partner=self.employee.partner_id, body='Sara alert')
        self.authenticate(self.other.login, 'api_nora_pass_123')
        self.assertEqual(self.api('POST', '/api/v1/notifications/read-all', {}).json(), {'updated': 1})
        self.assertEqual(self.api('POST', '/api/v1/notifications/read-all', {}).json(), {'updated': 0})
        self.authenticate('api_emp', 'api_emp_pass_123')
        employee_rows = self.api('GET', '/api/v1/notifications?unread=true').json()
        self.assertEqual(employee_rows['total'], 1)
        self.assertEqual(employee_rows['unread_count'], 1)

    def test_comment_excludes_author_and_marker_delivery_has_no_mail(self):
        task = self.env['project.task'].create({
            'name': 'Comment actor', 'project_id': self.project.id, 'company_id': self.env.company.id,
            'user_ids': [(4, self.other.id), (4, self.employee.id)],
        })
        task.with_user(self.other).message_post(
            body='Authored comment', message_type='comment', subtype_xmlid='mail.mt_comment',
        )
        rows = self.env['mail.notification'].sudo().search([
            ('mail_message_id.liwan_notification_kind', '=', 'comment'),
            ('mail_message_id.liwan_task_id', '=', task.id),
        ])
        self.assertEqual(rows.mapped('res_partner_id').ids, [self.employee.partner_id.id])
        self.assertTrue(all(row.notification_type == 'inbox' and not row.mail_mail_id for row in rows))

    def test_deadline_reminder_excludes_closed_archived_and_later_tasks(self):
        now = fields.Datetime.to_datetime('2026-01-01 21:00:00')
        self.other.tz = 'Asia/Riyadh'
        values = {
            'project_id': self.project.id, 'company_id': self.env.company.id,
            'user_ids': [(4, self.other.id)],
        }
        today = self.env['project.task'].create(dict(values, name='Due today', date_deadline='2026-01-01 22:00:00'))
        tomorrow = self.env['project.task'].create(dict(values, name='Due tomorrow', date_deadline='2026-01-02 21:00:00'))
        later = self.env['project.task'].create(dict(values, name='Due later', date_deadline='2026-01-03 21:00:00'))
        closed = self.env['project.task'].create(dict(values, name='Closed reminder', date_deadline='2026-01-01 22:00:00', state='1_done'))
        archived = self.env['project.task'].create(dict(values, name='Archived reminder', date_deadline='2026-01-01 22:00:00', active=False))
        self.env['project.task']._liwan_run_deadline_notifications(now=now)
        reminders = self.env['mail.message'].sudo().search([
            ('liwan_notification_kind', '=', 'deadline'),
            ('liwan_task_id', 'in', [today.id, tomorrow.id, later.id, closed.id, archived.id]),
        ])
        self.assertEqual(set(reminders.mapped('liwan_task_id').ids), {today.id, tomorrow.id})
        self.assertTrue(all(not notification.mail_mail_id for notification in reminders.mapped('notification_ids')))

    def test_deadline_dedup_adds_new_recipient_and_changed_deadline(self):
        now = fields.Datetime.now()
        task = self.env['project.task'].create({
            'name': 'Recipient deadline', 'project_id': self.project.id, 'company_id': self.env.company.id,
            'user_ids': [(4, self.other.id)], 'date_deadline': now + timedelta(hours=6),
        })
        self.env['project.task']._liwan_run_deadline_notifications(now=now)
        self.assertEqual(self.env['mail.message'].sudo().search_count([
            ('liwan_notification_kind', '=', 'deadline'), ('liwan_task_id', '=', task.id),
        ]), 1)
        task.write({'user_ids': [(6, 0, [self.other.id, self.employee.id])]})
        self.env['project.task']._liwan_run_deadline_notifications(now=now)
        self.assertEqual(self.env['mail.message'].sudo().search_count([
            ('liwan_notification_kind', '=', 'deadline'), ('liwan_task_id', '=', task.id),
        ]), 2)
        task.write({'date_deadline': now + timedelta(hours=7)})
        self.env['project.task']._liwan_run_deadline_notifications(now=now)
        messages = self.env['mail.message'].sudo().search([
            ('liwan_notification_kind', '=', 'deadline'), ('liwan_task_id', '=', task.id),
        ])
        self.assertEqual(len(messages), 4)
        self.assertTrue(all(not notification.mail_mail_id for notification in messages.mapped('notification_ids')))

    def test_malformed_query_is_422(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        response = self.api('GET', '/api/v1/notifications?limit=wat&unread=maybe')
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()['code'], 'invalid')
        unsupported = self.api('GET', '/api/v1/notifications?unexpected=1')
        self.assertEqual(unsupported.status_code, 422)
        self.assertEqual(unsupported.json()['field'], 'unexpected')

    def test_cross_company_and_hidden_notifications_are_excluded(self):
        company_b = self.env['res.company'].create({'name': 'Notify company B'})
        self.other.write({'company_ids': [(4, company_b.id)]})
        project_b = self.env['project.project'].with_company(company_b).create({
            'name': 'Foreign notify project', 'company_id': company_b.id,
        })
        foreign = self.env['project.task'].with_company(company_b).create({
            'name': 'Foreign notify task', 'project_id': project_b.id,
            'company_id': company_b.id, 'user_ids': [(4, self.other.id)],
        })
        foreign.with_company(company_b)._liwan_create_notification(
            kind='assignment', partner=self.other.partner_id, body='Foreign alert',
        )
        hidden_project = self.env['project.project'].create({
            'name': 'Hidden notify project', 'privacy_visibility': 'followers',
            'company_id': self.env.company.id, 'user_id': self.manager.id,
        })
        hidden = self.env['project.task'].create({
            'name': 'Hidden notify task', 'project_id': hidden_project.id,
            'company_id': self.env.company.id, 'user_ids': [(4, self.manager.id)],
        })
        hidden._liwan_create_notification(
            kind='assignment', partner=self.other.partner_id, body='Hidden alert',
        )
        visible = self.env['project.task'].with_user(self.manager).create({
            'name': 'Visible notify task', 'project_id': self.project.id,
            'user_ids': [(4, self.other.id)],
        })
        self.authenticate(self.other.login, 'api_nora_pass_123')
        body = self.api('GET', '/api/v1/notifications').json()
        listed = {item['task_id'] for item in body['items']}
        self.assertIn(visible.id, listed)
        self.assertNotIn(foreign.id, listed)
        self.assertNotIn(hidden.id, listed)
        foreign_row = self.env['mail.notification'].sudo().search([
            ('mail_message_id.liwan_task_id', '=', foreign.id),
            ('res_partner_id', '=', self.other.partner_id.id),
        ], limit=1)
        hidden_row = self.env['mail.notification'].sudo().search([
            ('mail_message_id.liwan_task_id', '=', hidden.id),
            ('res_partner_id', '=', self.other.partner_id.id),
        ], limit=1)
        self.assertTrue(foreign_row)
        self.assertTrue(hidden_row)
        self.assertEqual(
            self.api('POST', f'/api/v1/notifications/{foreign_row.id}/read', {}).status_code,
            404,
        )
        self.assertEqual(
            self.api('POST', f'/api/v1/notifications/{hidden_row.id}/read', {}).status_code,
            404,
        )

    def test_unrelated_readable_tasks_do_not_change_notification_total(self):
        task = self.env['project.task'].with_user(self.manager).create({
            'name': 'Narrow notify', 'project_id': self.project.id,
            'user_ids': [(4, self.other.id)],
        })
        extras = self.env['project.task'].create([
            {
                'name': f'Unrelated readable {index}',
                'project_id': self.project.id,
                'company_id': self.env.company.id,
                'user_ids': [(4, self.employee.id)],
            }
            for index in range(20)
        ])
        self.authenticate(self.other.login, 'api_nora_pass_123')
        body = self.api('GET', '/api/v1/notifications').json()
        listed = {item['task_id'] for item in body['items']}
        self.assertIn(task.id, listed)
        self.assertFalse(set(extras.ids) & listed)

    def test_readable_task_lookup_is_narrowed_to_recipient_candidates(self):
        notified = self.env['project.task'].with_user(self.manager).create({
            'name': 'Candidate notify', 'project_id': self.project.id,
            'user_ids': [(4, self.other.id)],
        })
        extras = self.env['project.task'].create([
            {
                'name': f'Extra readable {index}',
                'project_id': self.project.id,
                'company_id': self.env.company.id,
                'user_ids': [(4, self.employee.id)],
            }
            for index in range(20)
        ])
        env = self.env(user=self.other)
        self.env.flush_all()
        captured = []
        Task = env['project.task']
        orig_search = type(Task)._search

        def wrapped_search(records, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
            if records._name == 'project.task':
                captured.append((list(domain), bool(records.env.su), bypass_access))
            return orig_search(
                records, domain, offset=offset, limit=limit, order=order,
                active_test=active_test, bypass_access=bypass_access,
            )

        def candidate_searches(rows):
            found = []
            for domain, sudoed, bypass in rows:
                id_leaf = next((leaf for leaf in domain if tuple(leaf[:2]) == ('id', 'in')), None)
                if id_leaf is None:
                    continue
                found.append((set(id_leaf[2] or ()), sudoed, bypass, domain))
            return found

        with patch.object(type(Task), '_search', wrapped_search):
            readable = readable_active_task_ids(env)
        self.assertEqual(set(readable), {notified.id})
        first = candidate_searches(captured)
        self.assertEqual(len(first), 1)
        candidate_ids, sudoed, bypass, domain = first[0]
        self.assertFalse(sudoed)
        self.assertFalse(bypass)
        self.assertIn(('company_id', '=', env.company.id), domain)
        self.assertIn(('active', '=', True), domain)
        self.assertEqual(candidate_ids, {notified.id})
        self.assertFalse(set(extras.ids) & candidate_ids)
        more_extras = self.env['project.task'].create([
            {
                'name': f'More extra readable {index}',
                'project_id': self.project.id,
                'company_id': self.env.company.id,
                'user_ids': [(4, self.employee.id)],
            }
            for index in range(20)
        ])
        self.env.flush_all()
        captured.clear()
        with patch.object(type(Task), '_search', wrapped_search):
            again = readable_active_task_ids(env)
        self.assertEqual(set(again), {notified.id})
        second = candidate_searches(captured)
        self.assertEqual(len(second), 1)
        again_ids, again_sudoed, again_bypass, _ = second[0]
        self.assertFalse(again_sudoed)
        self.assertFalse(again_bypass)
        self.assertEqual(again_ids, {notified.id})
        self.assertFalse(set(more_extras.ids) & again_ids)
        # Proven bound: one caller-env task search of recipient candidates,
        # independent of unrelated readable task count. ORM may sudo inside
        # `_search` to apply ir.rule; that is not a sudo task search.
        # Unmeasured: mail.notification query cost vs inbox row count.
