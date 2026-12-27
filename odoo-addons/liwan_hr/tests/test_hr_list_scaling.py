# Part of Odoo. See LICENSE file for full copyright and licensing details.
import inspect
from types import SimpleNamespace
from unittest.mock import patch

from odoo import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_hr.controllers.lifecycle import runs
from odoo.addons.liwan_hr.controllers.recruitment import common, jobs


@tagged('post_install', '-at_install', 'liwan')
class TestHrListScaling(TransactionCase):
    """List work follows the page while ORM counts retain the caller's visibility."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.reader = new_test_user(
            cls.env, login='hr_list_scaling', name='HR list scaling reader',
            groups='liwan_core.group_employee', company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.reader, [{
            'role_id': cls.env.ref('liwan_hr.role_hr_manager').id,
            'company_id': cls.company.id,
        }])
        cls.job_rows = cls.env['hr.job'].create([
            {'name': f'HR list scaling job {index}', 'company_id': cls.company.id}
            for index in range(6)
        ])
        cls.env['hr.applicant'].create([
            {'partner_name': f'HR list scaling applicant {index}', 'job_id': job.id}
            for index, job in enumerate(cls.job_rows)
        ])
        cls.employee = cls.env['hr.employee'].create({
            'name': 'HR list scaling employee', 'company_id': cls.company.id,
        })
        cls.plan = cls.env['mail.activity.plan'].create({
            'name': 'HR list scaling plan', 'res_model': 'hr.employee',
            'hr_purpose': 'onboarding', 'company_id': cls.company.id,
        })
        cls.run_rows = cls.env['liwan.hr.plan.run'].create([
            {
                'employee_id': cls.employee.id, 'plan_id': cls.plan.id,
                'plan_date': '2026-11-02',
                **({'state': 'cancelled', 'cancel_reason': 'Cancelled fixture'} if index % 2 else {}),
            }
            for index in range(8)
        ])
        # Assignment-derived groups and policies must be current before caller-owned reads.
        cls.env.flush_all()
        cls.env.cr.precommit.run()

    def _caller_env(self):
        return self.env['hr.job'].with_user(self.reader).with_context(
            allowed_company_ids=self.company.ids,
        ).env

    def _jobs(self, **args):
        request = SimpleNamespace(
            env=self._caller_env(),
            httprequest=SimpleNamespace(args={'q': 'HR list scaling job', **args}),
        )
        with patch.object(jobs, 'request', request), patch.object(common, 'request', request):
            return inspect.unwrap(jobs.HrRecruitmentJobController.list_jobs)(
                jobs.HrRecruitmentJobController(),
            )

    def _runs(self, **args):
        request = SimpleNamespace(
            env=self._caller_env(),
            httprequest=SimpleNamespace(args={'employee_id': str(self.employee.id), **args}),
        )
        with patch.object(runs, 'request', request):
            return runs._list_runs('onboarding')

    def test_applicant_count_queries_do_not_grow_with_the_job_page(self):
        self._jobs(limit='1')

        def counted_page(limit):
            queries = []
            execute = self.env.cr.execute

            def record(query, params=None, log_exceptions=True):
                sql = query.code if hasattr(query, 'code') else str(query)
                if 'FROM "hr_applicant"' in sql:
                    queries.append(sql)
                return execute(query, params, log_exceptions)

            with patch.object(self.env.cr, 'execute', record):
                body = self._jobs(limit=str(limit))
            return body, len(queries)

        one, small_queries = counted_page(1)
        page, large_queries = counted_page(6)
        self.assertEqual((len(one['items']), len(page['items'])), (1, 6))
        self.assertEqual([item['application_count'] for item in page['items']], [1] * 6)
        self.assertEqual(small_queries, 1)
        self.assertEqual(large_queries, small_queries)

    def test_job_counts_keep_archived_jobs_and_caller_visible_ongoing_applicants(self):
        job = self.job_rows[0]
        applicants = self.env['hr.applicant']
        original = applicants.search([('job_id', '=', job.id)])
        self.assertEqual(len(original), 1)
        job.active = False
        # Stock job archival also archives its existing applications. A later
        # active application still contributes to this archived job's card.
        self.assertFalse(original.active)
        visible = applicants.create({'partner_name': 'Visible scaling applicant', 'job_id': job.id})
        hidden = applicants.create({'partner_name': 'Hidden scaling applicant', 'job_id': job.id})
        closed, refused, inactive = applicants.create([
            {'partner_name': 'Closed scaling applicant', 'job_id': job.id,
             'stage_id': self.env.ref('hr_recruitment.stage_job5').id},
            {'partner_name': 'Refused scaling applicant', 'job_id': job.id,
             'refuse_reason_id': self.env.ref('hr_recruitment.refuse_reason_1').id},
            {'partner_name': 'Archived scaling applicant', 'job_id': job.id, 'active': False},
        ])
        self.assertTrue(visible.active and hidden.active and closed.active and refused.active)
        self.assertFalse(visible.date_closed)
        self.assertFalse(visible.refuse_reason_id)
        self.assertTrue(closed.date_closed)
        self.assertTrue(refused.refuse_reason_id)
        self.assertFalse(inactive.active)
        foreign_company = self.env['res.company'].create({'name': 'HR list scaling other company'})
        foreign_job = self.env['hr.job'].create({
            'name': 'HR list scaling job foreign', 'company_id': foreign_company.id,
        })
        applicants.create({'partner_name': 'Foreign scaling applicant', 'job_id': foreign_job.id})
        self.env['ir.rule'].create({
            'name': 'Hide one applicant from scaling readers',
            'model_id': self.env['ir.model']._get_id('hr.applicant'),
            'domain_force': repr([('id', '!=', hidden.id)]),
        })
        self.env.flush_all()

        body = self._jobs(active='all')
        by_id = {item['id']: item for item in body['items']}
        self.assertEqual((body['total'], len(by_id)), (6, 6))
        self.assertEqual(by_id[job.id]['application_count'], 1)
        self.assertFalse(by_id[job.id]['active'])
        self.assertNotIn(foreign_job.id, by_id)
        self.assertNotIn(job.id, {item['id'] for item in self._jobs()['items']})
        archived = self._jobs(active='false')
        self.assertEqual([item['id'] for item in archived['items']], job.ids)
        self.assertEqual(archived['total'], 1)
        empty = self._jobs(active='all', offset='100')
        self.assertEqual(empty, {'items': [], 'total': 6})

    def _assert_run_page_serializes_only_its_rows(self, **args):
        serialized = []
        dump = runs.dump_run

        def record(run):
            serialized.append(run.id)
            return dump(run)

        with patch.object(runs, 'dump_run', record):
            body = self._runs(limit='2', offset='1', **args)
        candidates = self.run_rows.filtered(lambda run: run.state == 'cancelled') if args else self.run_rows
        expected = list(reversed(candidates.ids))[1:3]
        self.assertEqual([item['id'] for item in body['items']], expected)
        self.assertEqual(body['total'], len(candidates))
        self.assertEqual(serialized, expected)

    def test_unfiltered_run_page_serializes_only_the_returned_rows(self):
        self._assert_run_page_serializes_only_its_rows()

    def test_cancelled_run_page_serializes_only_the_returned_rows(self):
        self._assert_run_page_serializes_only_its_rows(state='cancelled')

    def test_run_page_beyond_the_end_serializes_nothing_and_keeps_the_total(self):
        serialized = []
        dump = runs.dump_run

        def record(run):
            serialized.append(run.id)
            return dump(run)

        with patch.object(runs, 'dump_run', record):
            body = self._runs(limit='2', offset='100')
        self.assertEqual(body, {'items': [], 'total': 8})
        self.assertEqual(serialized, [])

    def test_derived_run_states_keep_empty_open_and_archived_done_checklists(self):
        completed = self.run_rows[0]
        activity = self.env['mail.activity'].create({
            'res_model_id': self.env['ir.model']._get_id('hr.employee'),
            'res_id': self.employee.id, 'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
            'summary': 'Completed scaling step', 'user_id': self.reader.id,
        })
        completed.activity_ids = [Command.link(activity.id)]
        activity.action_feedback(feedback='Completed')
        self.env.flush_all()

        done = self._runs(state='done', limit='1')
        self.assertEqual([item['id'] for item in done['items']], completed.ids)
        self.assertEqual((done['total'], done['items'][0]['done'], done['items'][0]['total']), (1, 1, 1))
        opened = self._runs(state='open', limit='1', offset='1')
        self.assertEqual([item['id'] for item in opened['items']], [self.run_rows[4].id])
        self.assertEqual(opened['total'], 3)
