# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Native integration cases; run only through the authorized scratch Odoo runner."""
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api
from odoo.exceptions import AccessError
from odoo.orm.registry import DummyRLock
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_platform.models import ir_http, support_visit
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_platform.models.support_visit import SupportVisitAuthority
from odoo.addons.liwan_platform.support_entry import (
    CheckedSupportEntry,
    SupportEntryEmployee,
)

WORKSPACE = '6f1c3d8e-0b52-4a7e-9d34-2c8f5e7a1b90'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportVisit(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        cls.tenant_profile._liwan_initialize_legacy_policy(cls.env['liwan.feature.registry']._liwan_installed_module_ids())
        cls.tenant_profile.write({'support_access_enabled': True})
        cls.worker = cls.tenant_profile._liwan_ensure_support_account('Support team', 'support_visit@vendor.example')
        cls.person = new_test_user(cls.env, login='support_visit_person', groups='base.group_user')

    def setUp(self):
        super().setUp()
        self.visits = self.env['liwan.support.visit'].with_context(**{OPERATOR_CONTEXT: True})
        self.now = datetime(2026, 12, 28, 20, 0)
        seconds = int(self.now.replace(tzinfo=timezone.utc).timestamp())
        self.claims = CheckedSupportEntry(str(uuid4()), WORKSPACE, SupportEntryEmployee(7, 'سارة أحمد'), seconds, seconds + 60)
        self.proof = SupportVisitAuthority('liwan-workspace', 'staff-subject', str(uuid4()), 7, 'سارة أحمد',
                                           'Customer requested help', WORKSPACE, self.claims.entry_id, self.worker.id, True, True)
        self.start_patch = patch.object(support_visit, '_now', return_value=self.now)
        self.start_patch.start()
        self.addCleanup(self.start_patch.stop)
        self.patch(type(self.visits), '_liwan_local_workspace_id', lambda _self: WORKSPACE)
        self.patch(type(self.visits), '_liwan_live_authority', lambda _self, _entry, _deadline=None: self.proof)
        # Classification is established by the runner. Do not silently reclassify an independent database.
        self.assertEqual(self.tenant_profile.commercial_mode, 'saas', 'run the authorized SaaS scratch fixture')

    def redeem(self, claims=None):
        return self.visits._liwan_redeem(self.claims if claims is None else claims)

    def test_support_logout_cursor_choice_preserves_ordinary_dynamic_readonly(self):
        controller, rule, args = object(), object(), {'id': 7}
        seen = []

        def original(*values):
            seen.append(values)
            return True

        with patch.object(ir_http, 'request', SimpleNamespace(session={})):
            self.assertTrue(ir_http._support_logout_readonly(True, controller, rule, args))
            self.assertFalse(ir_http._support_logout_readonly(False, controller, rule, args))
            self.assertTrue(ir_http._support_logout_readonly(original, controller, rule, args))
        self.assertEqual(seen, [(controller, rule, args)])
        with patch.object(ir_http, 'request', SimpleNamespace(session={ir_http.SUPPORT_VISIT_KEY: self.claims.entry_id})):
            self.assertFalse(ir_http._support_logout_readonly(original, controller, rule, args))
        self.assertEqual(len(seen), 1)

    def test_redemption_persists_attribution_and_unique_spent_entry(self):
        visit = self.redeem()
        self.assertEqual((visit.entry_id, visit.issuer, visit.subject, visit.grant_id),
                         (self.claims.entry_id, self.proof.issuer, self.proof.subject, self.proof.grant_id))
        self.assertEqual((visit.employee_id, visit.employee_name, visit.reason), (7, 'سارة أحمد', self.proof.reason))
        self.assertEqual(visit.expires_at, self.now + timedelta(minutes=30))
        self.assertNotIn('token', visit._fields)
        with self.assertRaises(AccessError):
            self.redeem()
        self.assertEqual(self.visits.search_count([('entry_id', '=', self.claims.entry_id)]), 1)

    def test_spent_entry_refusal_produces_no_database_error_log(self):
        self.redeem()
        # A normal replay must be rejected before an INSERT, whose failed SQL
        # would otherwise log the employee name and the customer's reason.
        with self.assertNoLogs('odoo.sql_db', level='ERROR'), self.assertRaises(AccessError):
            self.redeem()
        self.assertEqual(self.visits.search_count([('entry_id', '=', self.claims.entry_id)]), 1)

    def test_wrong_workspace_expired_or_tampered_claims_consume_nothing(self):
        for claims in (replace(self.claims, workspace_id=str(uuid4())), replace(self.claims, exp=self.claims.iat),
                       replace(self.claims, employee=SupportEntryEmployee(8, 'Other')), {'entry_id': self.claims.entry_id}):
            with self.subTest(claims=claims), self.assertRaises(AccessError):
                self.redeem(claims)
        self.assertFalse(self.visits.search([]))

    def test_authority_that_ages_while_waiting_for_locks_is_not_admitted(self):
        clock = [100.0]

        def stale_authority(_self, _entry, _deadline=None):
            clock[0] += 2
            return self.proof

        with patch.object(support_visit, 'monotonic', side_effect=lambda: clock[0]):
            with patch.object(type(self.visits), '_liwan_live_authority', stale_authority), self.assertRaises(AccessError):
                self.redeem()
        self.assertFalse(self.visits.search([('entry_id', '=', self.claims.entry_id)]))
        visit = self.redeem()
        with patch.object(support_visit, 'monotonic', side_effect=lambda: clock[0]):
            with patch.object(type(self.visits), '_liwan_live_authority', stale_authority), self.assertRaises(AccessError):
                visit._liwan_check_request(self.worker.id)

    def test_support_lock_timeout_is_scoped_to_the_operation(self):
        cursor = self.env.cr
        cursor.execute("SELECT current_setting('lock_timeout')")
        original = cursor.fetchone()[0]
        cursor.execute("SELECT set_config('lock_timeout', '321ms', true)")
        try:
            self.redeem()
            cursor.execute("SELECT current_setting('lock_timeout')")
            self.assertEqual(cursor.fetchone()[0], '321ms')
            with self.assertRaises(AccessError):
                self.visits._liwan_locked_profile(deadline=monotonic() - 1)
            cursor.execute("SELECT current_setting('lock_timeout')")
            self.assertEqual(cursor.fetchone()[0], '321ms')
        finally:
            cursor.execute("SELECT set_config('lock_timeout', %s, true)", [original])

    def test_switch_off_before_redemption_refuses_without_spending(self):
        self.tenant_profile.write({'support_access_enabled': False})
        with self.assertRaises(AccessError):
            self.redeem()
        self.assertFalse(self.visits.search([]))

    def test_grant_and_identity_substitution_or_missing_reason_refuses(self):
        for changes in ({'platform_granted': False}, {'workspace_granted': False}, {'employee_name': 'Other'},
                        {'worker_user_id': self.person.id}, {'entry_id': str(uuid4())}, {'reason': ''}):
            with self.subTest(changes=changes), self.assertRaises(AccessError):
                self.proof = replace(self.proof, **changes)
                self.redeem()
            self.proof = replace(self.proof, platform_granted=True, workspace_granted=True, employee_name='سارة أحمد',
                                 worker_user_id=self.worker.id, entry_id=self.claims.entry_id, reason='Customer requested help')
        self.assertFalse(self.visits.search([]))

    def test_original_grant_is_checked_each_request_and_regrant_never_revives(self):
        visit = self.redeem()
        self.assertTrue(visit._liwan_check_request(self.worker.id))
        original = self.proof
        self.proof = replace(original, grant_id=str(uuid4()))
        self.assertFalse(visit._liwan_check_request(self.worker.id))
        self.assertEqual(visit.end_reason, 'authority_lost')
        self.proof = original
        self.assertFalse(visit._liwan_check_request(self.worker.id))

    def test_authority_unavailable_ends_visit_and_success_cannot_revive_it(self):
        visit = self.redeem()
        original = self.proof
        self.proof = None
        self.assertFalse(visit._liwan_check_request(self.worker.id))
        self.assertTrue(visit.ended_at)
        self.proof = original
        self.assertFalse(visit._liwan_check_request(self.worker.id))

    def test_thirty_minute_boundary_is_terminal_and_replay_stays_spent(self):
        visit = self.redeem()
        with patch.object(support_visit, '_now', return_value=visit.expires_at - timedelta(microseconds=1)):
            self.assertTrue(visit._liwan_check_request(self.worker.id))
        with patch.object(support_visit, '_now', return_value=visit.expires_at):
            self.assertFalse(visit._liwan_check_request(self.worker.id))
        self.assertEqual(visit.end_reason, 'expired')
        with self.assertRaises(AccessError):
            self.redeem()

    def test_switch_transaction_closes_visits_permanently(self):
        visit = self.redeem()
        service = self.env['liwan.access.service'].with_company(self.tenant_profile.root_company_id)
        # Retain real locking/writes; authorization belongs to the existing switch tests.
        self.patch(type(service), '_liwan_require_account_administrator', lambda _self: None)
        self.patch(type(service), '_liwan_has_capability', lambda *_args, **_kwargs: True)
        service._liwan_set_support_access(service._liwan_support_access()['version'], False, False)
        self.assertEqual(visit.end_reason, 'support_disabled')
        service._liwan_set_support_access(service._liwan_support_access()['version'], True, False)
        self.assertFalse(visit._liwan_check_request(self.worker.id))

    def test_crud_is_private_even_for_operator_and_customer_has_no_read_acl(self):
        visit = self.redeem()
        for operation in (lambda: self.visits.create({}), lambda: visit.write({'expires_at': self.now}), visit.unlink):
            with self.assertRaises(AccessError):
                operation()
        with self.assertRaises(AccessError):
            visit.with_user(self.person).read(['employee_name'])
        with self.assertRaises(AccessError):
            self.visits.with_user(self.person)._liwan_redeem(self.claims)

    def test_two_employees_keep_separate_original_authority(self):
        first = self.redeem()
        first_proof = self.proof
        second_claims = replace(self.claims, entry_id=str(uuid4()), employee=SupportEntryEmployee(9, 'أحمد'))
        second_proof = replace(first_proof, entry_id=second_claims.entry_id, subject='other-subject',
                               grant_id=str(uuid4()), employee_id=9, employee_name='أحمد')
        self.proof = second_proof
        second = self.redeem(second_claims)
        proofs = {first.entry_id: None, second.entry_id: second_proof}
        self.patch(type(self.visits), '_liwan_live_authority', lambda _self, entry, _deadline=None: proofs[entry])
        self.assertFalse(first._liwan_check_request(self.worker.id))
        self.assertTrue(second._liwan_check_request(self.worker.id))
        self.assertFalse(second.ended_at)

    def test_provider_exception_ends_access_and_wrong_worker_does_not_enter(self):
        visit = self.redeem()
        self.assertFalse(visit._liwan_check_request(self.person.id))
        self.assertEqual(visit.end_reason, 'authority_lost')
        self.claims = replace(self.claims, entry_id=str(uuid4()))
        self.proof = replace(self.proof, entry_id=self.claims.entry_id)
        other = self.redeem()

        def unavailable(_self, _entry, _deadline=None):
            message = 'unavailable'
            raise TimeoutError(message)

        self.patch(type(self.visits), '_liwan_live_authority', unavailable)
        self.assertFalse(other._liwan_check_request(self.worker.id))
        self.assertEqual(other.end_reason, 'authority_lost')

    def test_provider_default_and_unbound_workspace_are_closed(self):
        self.patch(type(self.visits), '_liwan_local_workspace_id', lambda _self: None)
        with self.assertRaises(AccessError):
            self.redeem()

    def test_interleaved_off_then_on_cannot_resurrect_a_previous_visit(self):
        visit = self.redeem()
        self.tenant_profile.write({'support_access_enabled': False})
        self.assertFalse(visit._liwan_check_request(self.worker.id))
        self.tenant_profile.write({'support_access_enabled': True})
        self.assertFalse(visit._liwan_check_request(self.worker.id))
        with self.assertRaises(AccessError):
            self.redeem()


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportVisitConcurrency(TransactionCase):
    def test_two_cursors_redeem_exactly_once(self):
        if not self.env.cr.dbname.startswith('liwan_scratch_'):
            self.fail('Committed support races require a liwan_scratch_ database.')
        claims = None
        cursors, threads, errors, outcomes = [], [], [], []
        created_worker = False
        original_enabled = None
        worker_id = None
        with self.registry.cursor() as setup_cursor:
            env = api.Environment(setup_cursor, SUPERUSER_ID, {OPERATOR_CONTEXT: True})
            profile = env.ref('liwan_platform.tenant_profile')
            self.assertEqual(profile.commercial_mode, 'saas')
            original_enabled = profile.support_access_enabled
            profile.write({'support_access_enabled': True})
            created_worker = not bool(env.ref('liwan_platform.support_account', raise_if_not_found=False))
            worker = profile._liwan_ensure_support_account('Scratch support race', 'support_race@vendor.example')
            worker_id = worker.id
            now = datetime.now(timezone.utc)
            seconds = int(now.timestamp())
            claims = CheckedSupportEntry(str(uuid4()), WORKSPACE, SupportEntryEmployee(7, 'Sara'), seconds, seconds + 60)
            proof = SupportVisitAuthority('scratch-issuer', 'scratch-subject', str(uuid4()), 7, 'Sara',
                                         'Scratch concurrent redemption', WORKSPACE, claims.entry_id, worker.id, True, True)
            setup_cursor.commit()
        model = type(self.env['liwan.support.visit'])
        self.patch(model, '_liwan_local_workspace_id', lambda _self: WORKSPACE)
        self.patch(model, '_liwan_live_authority', lambda _self, entry, _deadline=None: proof if entry == claims.entry_id else None)
        barrier = threading.Barrier(2)
        try:
            environments = []
            for _index in range(2):
                cursor = self.registry.cursor()
                cursors.append(cursor)
                # Bound waits on actual PG locks; never execute SQL on Odoo tables.
                cursor.execute("SET LOCAL lock_timeout = '5s'")
                environments.append(api.Environment(cursor, SUPERUSER_ID, {OPERATOR_CONTEXT: True}))

            def redeem(env):
                try:
                    barrier.wait(5)
                    for _attempt in range(2):
                        try:
                            visit = env['liwan.support.visit']._liwan_redeem(claims)
                            visit_id = visit.id
                            env.cr.commit()
                            outcomes.append(('accepted', visit_id))
                            return
                        except SerializationFailure:
                            env.cr.rollback()
                            env.clear()
                            env.cr.execute("SET LOCAL lock_timeout = '5s'")
                        except AccessError:
                            env.cr.rollback()
                            outcomes.append(('refused', None))
                            return
                    errors.append('serialization retry exhausted')
                except Exception as error:  # noqa: BLE001 -- pass actual worker failures to the asserting test thread.
                    errors.append(error)
                    env.cr.rollback()

            threads = [threading.Thread(target=redeem, args=(env,), daemon=True) for env in environments]
            with mute_logger('odoo.sql_db'):
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(12)
                self.assertFalse(any(thread.is_alive() for thread in threads), 'support race timed out')
            self.assertEqual(errors, [])
            self.assertEqual(sorted(outcome for outcome, _id in outcomes), ['accepted', 'refused'])
            with self.registry.cursor() as check_cursor:
                env = api.Environment(check_cursor, SUPERUSER_ID, {OPERATOR_CONTEXT: True})
                self.assertEqual(env['liwan.support.visit'].search_count([('entry_id', '=', claims.entry_id)]), 1)
                with self.assertRaises(AccessError):
                    env['liwan.support.visit']._liwan_redeem(claims)
                check_cursor.rollback()
        finally:
            # PG lock_timeout bounds workers before cleanup; never close an active cursor.
            for thread in threads:
                thread.join(6)
            if any(thread.is_alive() for thread in threads):
                self.fail('support race workers remained active; preserve fixture for investigation')
            for cursor in cursors:
                cursor.rollback()
                cursor.close()
            with self.registry.cursor() as cleanup_cursor:
                env = api.Environment(cleanup_cursor, SUPERUSER_ID, {OPERATOR_CONTEXT: True})
                visits = env['liwan.support.visit'].search([('entry_id', '=', claims.entry_id)])
                # Test-owned uniquely identified rows only, bypass immutable public deletion.
                super(support_visit.LiwanSupportVisit, visits).unlink()
                env.ref('liwan_platform.tenant_profile').write({'support_access_enabled': original_enabled})
                if created_worker:
                    worker = env['res.users'].browse(worker_id).exists()
                    contact = worker.partner_id
                    env['ir.model.data'].search([
                        ('module', '=', 'liwan_platform'), ('name', 'in', ['support_account', 'support_account_contact']),
                    ]).unlink()
                    worker.unlink()
                    contact.unlink()
                    env.registry.clear_cache()
                cleanup_cursor.commit()

    def test_overlapping_valid_session_gates_both_allow_without_mutating_profile(self):
        if not self.env.cr.dbname.startswith('liwan_scratch_'):
            self.fail('Committed support races require a liwan_scratch_ database.')
        entry_id = str(uuid4())
        outcomes, errors, threads, calls = [], [], [], []
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {OPERATOR_CONTEXT: True})
            profile = env.ref('liwan_platform.tenant_profile')
            original_enabled = profile.support_access_enabled
            created_worker = not bool(env.ref('liwan_platform.support_account', raise_if_not_found=False))
            profile.write({'support_access_enabled': True})
            worker = profile._liwan_ensure_support_account('Scratch support gate', 'support_gate@vendor.example')
            worker_id = worker.id
            seconds = int(datetime.now(timezone.utc).timestamp())
            claims = CheckedSupportEntry(entry_id, WORKSPACE, SupportEntryEmployee(7, 'Sara'), seconds, seconds + 60)
            proof = SupportVisitAuthority('scratch-issuer', 'scratch-subject', str(uuid4()), 7, 'Sara',
                                         'Scratch overlapping requests', WORKSPACE, entry_id, worker_id, True, True)
            model = type(env['liwan.support.visit'])
            self.patch(model, '_liwan_local_workspace_id', lambda _self: WORKSPACE)
            self.patch(model, '_liwan_live_authority', lambda _self, _entry, _deadline=None: proof)
            env['liwan.support.visit']._liwan_redeem(claims)
            revision = profile.support_visit_revision
            cursor.commit()
        barrier = threading.Barrier(2)

        def authority(_self, _entry, _deadline=None):
            calls.append(threading.get_ident())
            barrier.wait(5)
            return proof

        def check():
            try:
                outcomes.append(self.env['liwan.support.visit']._liwan_session_visit(entry_id, worker_id))
            except Exception as error:  # noqa: BLE001 -- report real concurrent production-gate failures to the parent test.
                errors.append(error)

        self.patch(model, '_liwan_live_authority', authority)
        # Stock cross-thread harness patch releases the bootstrap registry lock.
        # Keep real independent PostgreSQL cursors and all authorization gates.
        with patch.object(type(self.registry), '_lock', DummyRLock()):
            try:
                threads = [threading.Thread(target=check, daemon=True) for _index in range(2)]
                with mute_logger('odoo.sql_db'):
                    for thread in threads:
                        thread.start()
                    for thread in threads:
                        thread.join(12)
                self.assertFalse(any(thread.is_alive() for thread in threads), 'support gate overlap timed out')
                self.assertEqual(errors, [])
                self.assertEqual(outcomes, [True, True])
                self.assertEqual(len(calls), 2, 'healthy revalidation must not need serialization retries')
                with self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, {OPERATOR_CONTEXT: True})
                    self.assertEqual(env.ref('liwan_platform.tenant_profile').support_visit_revision, revision)
                    visit = env['liwan.support.visit'].search([('entry_id', '=', entry_id)])
                    self.assertFalse(visit.ended_at)

                # A separate committed transaction holds the actual company
                # advisory lock. The production gate must finish without waiting
                # for us to release it, including its transaction-local timeout.
                reached, done = threading.Event(), threading.Event()
                contention_errors, contention_results = [], []

                def live_authority(_self, _entry, _deadline=None):
                    reached.set()
                    return proof

                def contended_check():
                    try:
                        contention_results.append(self.env['liwan.support.visit']._liwan_session_visit(entry_id, worker_id))
                    except Exception as error:  # noqa: BLE001 -- assert the real bounded production refusal below.
                        contention_errors.append(error)
                    finally:
                        done.set()

                self.patch(model, '_liwan_live_authority', live_authority)
                with self.registry.cursor() as holder:
                    env = api.Environment(holder, SUPERUSER_ID, {OPERATOR_CONTEXT: True})
                    profile = env.ref('liwan_platform.tenant_profile')
                    env['liwan.access.service']._liwan_lock_company(profile.root_company_id)
                    blocked = threading.Thread(target=contended_check, daemon=True)
                    threads.append(blocked)
                    started = monotonic()
                    blocked.start()
                    try:
                        self.assertTrue(reached.wait(2), 'contention did not reach live authority')
                        bounded = done.wait(2.5)
                        elapsed = monotonic() - started
                    finally:
                        holder.rollback()
                    blocked.join(3)
                self.assertTrue(bounded, 'gate waited for the held transaction instead of its own deadline')
                self.assertLess(elapsed, 2.5)
                self.assertEqual(contention_results, [False])
                self.assertEqual(contention_errors, [])
                with self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, {OPERATOR_CONTEXT: True})
                    visit = env['liwan.support.visit'].search([('entry_id', '=', entry_id)])
                    self.assertEqual(visit.end_reason, 'authority_lost')
            finally:
                for thread in threads:
                    thread.join(6)
                if any(thread.is_alive() for thread in threads):
                    self.fail('support gate workers remained active; preserve fixture')
                with self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, {OPERATOR_CONTEXT: True})
                    visit = env['liwan.support.visit'].search([('entry_id', '=', entry_id)])
                    super(support_visit.LiwanSupportVisit, visit).unlink()
                    env.ref('liwan_platform.tenant_profile').write({'support_access_enabled': original_enabled})
                    if created_worker:
                        worker = env['res.users'].browse(worker_id)
                        partner = worker.partner_id
                        env['ir.model.data'].search([('module', '=', 'liwan_platform'),
                                                    ('name', 'in', ['support_account', 'support_account_contact'])]).unlink()
                        worker.unlink()
                        partner.unlink()
                        env.registry.clear_cache()
                    cursor.commit()
