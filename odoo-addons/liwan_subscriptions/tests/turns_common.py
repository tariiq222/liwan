# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextlib import contextmanager
from unittest.mock import patch

from odoo import SUPERUSER_ID, api

from .test_subscription_concurrency import CommittedCustomerCase
from odoo.addons.base.models import ir_cron


class RowBudget:
    """Stands in for ``_commit_progress``: a call of the run (``begin``) has time for ``rows`` subscriptions. ``remaining`` is
    what the run reported last."""

    def __init__(self, rows):
        self.rows = self.left = rows
        self.remaining = None

    def begin(self):
        self.left = self.rows

    def commit(self, processed=0, *, remaining=None):
        self.left -= processed
        self.remaining = self.remaining - processed if remaining is None else remaining
        return max(self.left, 0)


class CommittedTurnsCase(CommittedCustomerCase):
    """Five committed subscriptions (``self.ids``) and the real loop of Odoo's cron on them, on real cursors. ``self.visits``
    collects the ids a run visited; a test makes the run record itself there."""

    def setUp(self):
        super().setUp()
        self.visits = []
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_feature_write', lambda service, key: True)
        self.patch(type(self.env['liwan.subscription']), '_liwan_notify', lambda record, *args, **kwargs: False)
        with self.registry.cursor() as cursor:
            settings = api.Environment(cursor, SUPERUSER_ID, {})['liwan.subscriptions.settings']._liwan_current()
            one_live = settings.one_live_per_customer
            settings.one_live_per_customer = False
            self.ids = [self.create(cursor).id for _ in range(5)]
            settings.one_live_per_customer = one_live

    def forget_cron(self, xmlid):
        """Remove what a run of the cron leaves in the database, now and when the test ends."""
        cron_id = self.env.ref(xmlid).id

        def forget():
            with self.registry.cursor() as cursor:
                cursor.execute('DELETE FROM ir_cron_progress WHERE cron_id = %s', [cron_id])
                cursor.execute('DELETE FROM ir_cron_trigger WHERE cron_id = %s', [cron_id])
        forget()
        self.addCleanup(forget)

    def job(self, xmlid, seconds=0):
        """One job of the cron with time for two rows: Odoo calls the run twice and each call has time for one. With
        ``seconds`` one call has time for every row. The status and the ids it visited."""
        before = len(self.visits)
        with patch.object(ir_cron, 'MIN_TIME_PER_JOB', seconds), patch.object(ir_cron, 'MIN_RUNS_PER_JOB', 2), \
                self.registry.cursor() as cursor:
            Cron = self.registry['ir.cron']
            status = Cron._run_job(Cron._acquire_one_job(cursor, self.env.ref(xmlid).id, include_not_ready=True))
        return status, self.visits[before:]

    @contextmanager
    def held(self, subscription_id):
        """Another transaction holds the row."""
        with self.registry.cursor() as holder:
            holder.execute('SELECT id FROM liwan_subscription WHERE id = %s FOR NO KEY UPDATE', [subscription_id])
            yield
            holder.rollback()

    def assert_every_row_has_its_turn(self, xmlid):
        """Two whole passes of three jobs each."""
        first, second, third, fourth, fifth = self.ids
        for _ in range(2):
            self.assertEqual(self.job(xmlid), ('partially done', [first, second]))
            self.assertEqual(self.job(xmlid), ('partially done', [third, fourth]))
            self.assertEqual(self.job(xmlid), ('fully done', [fifth]))

    def assert_a_held_row_keeps_its_place(self, xmlid):
        """The first row is held by another transaction for a whole pass: the pass ends without it, the next begins with it."""
        first, second, third, fourth, fifth = self.ids
        with self.held(first):
            self.assertEqual(self.job(xmlid), ('partially done', [second, third]))
            self.assertEqual(self.job(xmlid), ('partially done', [fourth, fifth]))
            self.assertEqual(self.job(xmlid), ('fully done', []))
        self.assertEqual(self.job(xmlid), ('partially done', [first, second]))
