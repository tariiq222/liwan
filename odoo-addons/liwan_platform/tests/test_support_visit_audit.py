# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Support identity follows the real audit event, never a caller's context."""
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from werkzeug.test import EnvironBuilder

from odoo import http
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, new_test_user, tagged
from odoo.tests.common import TEST_CURSOR_COOKIE_NAME

from odoo.addons.liwan_platform.models import support_visit
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_platform.models.support_visit import SupportVisitAuthority
from odoo.addons.liwan_platform.support_entry import (
    CheckedSupportEntry,
    SupportEntryEmployee,
)

WORKSPACE = '6f1c3d8e-0b52-4a7e-9d34-2c8f5e7a1b90'


class SupportVisitAuditCase(HttpCase):
    """Shared request/visit fixture for lower-service and application audit hooks."""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        cls.tenant_profile._liwan_initialize_legacy_policy(cls.env['liwan.feature.registry']._liwan_installed_module_ids())
        cls.tenant_profile.write({'support_access_enabled': True})
        cls.worker = cls.tenant_profile._liwan_ensure_support_account('Support team', 'support_audit@vendor.example')
        cls.person = new_test_user(cls.env, login='support_audit_person', groups='base.group_user')

    def setUp(self):
        super().setUp()
        self.assertEqual(self.tenant_profile.commercial_mode, 'saas', 'run the authorized SaaS scratch fixture')
        self.visits = self.env['liwan.support.visit'].with_context(**{OPERATOR_CONTEXT: True})
        self.now = datetime(2026, 12, 28, 20, 0)
        self.proofs = {}
        self.patch(type(self.visits), '_liwan_local_workspace_id', lambda _self: WORKSPACE)
        self.patch(type(self.visits), '_liwan_live_authority', lambda _self, entry, _deadline=None: self.proofs.get(entry))
        self.clock = patch.object(support_visit, '_now', return_value=self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def _visit(self, employee_id=7, name='سارة أحمد'):
        seconds = int(self.now.replace(tzinfo=timezone.utc).timestamp())
        claims = CheckedSupportEntry(str(uuid4()), WORKSPACE, SupportEntryEmployee(employee_id, name), seconds, seconds + 60)
        self.proofs[claims.entry_id] = SupportVisitAuthority(
            'liwan-workspace', str(uuid4()), str(uuid4()), employee_id, name, 'Customer requested help',
            WORKSPACE, claims.entry_id, self.worker.id, True, True,
        )
        return self.visits._liwan_redeem(claims)

    @contextmanager
    def _request(self, visit=None, user=None, *, verify=True, context=None):
        user = user or self.worker
        # Use the same exact cookie/key scope as HttpCase.url_open; no wildcard
        # cursor admission and no application authorization is changed.
        with self.allow_requests(), closing(EnvironBuilder(
            path='/api/v1/me', method='GET',
            headers={'Cookie': f'{TEST_CURSOR_COOKIE_NAME}={self.http_request_key}'},
        )) as builder, http.HTTPRequest(builder.get_environ()) as raw:
            current = http.Request(raw)
            current.env = self.env(user=user, context=context or {})
            current.registry = self.registry
            current.db = self.env.cr.dbname
            current.session = http.Session({
                **http.get_default_session(), 'uid': user.id, 'db': current.db,
                'liwan_support_visit': visit.entry_id if visit else None,
            }, 'audit-test')
            http._request_stack.push(current)
            try:
                if visit and verify:
                    self.env['ir.http']._liwan_check_support_session()
                yield current
            finally:
                self.assertIs(http._request_stack.pop(), current)

    def _event(self, user=None, context=None):
        return self.env['liwan.access.audit'].with_user(user or self.worker).with_context(context or {})._liwan_log(
            'support_audit_test', self.env.company,
        )

    def _links(self, event=None):
        self.assertIn('liwan.support.visit.audit', self.env, 'sensitive events need an attributable support visit')
        domain = [('audit_model', '=', event._name), ('audit_id', '=', event.id)] if event else []
        return self.env['liwan.support.visit.audit'].search(domain)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportVisitAudit(SupportVisitAuditCase):
    def test_two_employees_on_one_protected_account_link_to_their_own_verified_visits(self):
        first = self._visit()
        second = self._visit(8, 'عمر خالد')
        with self._request(first):
            first_event = self._event()
        with self._request(second):
            second_event = self._event()
        self.assertEqual(first_event.actor_id, second_event.actor_id)
        self.assertEqual(self._links(first_event).visit_id, first)
        self.assertEqual(self._links(second_event).visit_id, second)
        self.assertEqual(self._links(first_event).visit_id.employee_id, 7)
        self.assertEqual(self._links(second_event).visit_id.employee_id, 8)

    def test_context_session_and_untyped_request_claims_never_attribute_an_ordinary_call(self):
        visit = self._visit()
        claims = {'liwan_support_visit': visit.entry_id, 'support_visit_id': visit.id,
                  'employee_id': 7, '_liwan_support_checked': True}
        standalone = self._event(self.person, claims)
        with self._request(visit, self.person, verify=False, context=claims) as current:
            current._liwan_support_checked = True
            current._liwan_support_audit = SimpleNamespace(visit_id=visit.id, worker_user_id=self.person.id)
            ordinary = self._event(self.person, claims)
        with self._request(visit, verify=False):
            unverified = self._event()
        self.assertFalse(self._links(standalone) | self._links(ordinary) | self._links(unverified))

    def test_event_and_attribution_roll_back_together(self):
        visit = self._visit()
        with self._request(visit), self.assertRaisesRegex(RuntimeError, 'rollback audit'), self.env.cr.savepoint():
            event = self._event()
            self.assertEqual(self._links(event).visit_id, visit)
            event_id = event.id
            message = 'rollback audit'
            raise RuntimeError(message)
        self.assertFalse(self.env['liwan.access.audit'].browse(event_id).exists())
        self.assertFalse(self._links())

    def test_link_failure_cannot_leave_an_event_even_if_the_caller_catches_it(self):
        visit = self._visit()
        before = self.env['liwan.access.audit'].search_count([('action', '=', 'support_audit_test')])
        self.assertIn('liwan.support.visit.audit', self.env)
        links = self.env['liwan.support.visit.audit']
        with self._request(visit), patch.object(type(links), '_liwan_link_event', side_effect=AccessError('link refused')):
            with self.assertRaises(AccessError):
                self._event()
        self.assertEqual(self.env['liwan.access.audit'].search_count([('action', '=', 'support_audit_test')]), before)
        self.assertFalse(self._links())

    def test_customer_and_support_cannot_read_or_mutate_the_private_link_or_gain_admin(self):
        visit = self._visit()
        with self._request(visit):
            event = self._event()
            with self.assertRaises(AccessError):
                self.env['liwan.access.service'].with_user(self.worker)._liwan_require_account_administrator()
            with self.assertRaises(AccessError):
                self.tenant_profile.with_user(self.worker).write({'support_access_enabled': False})
        link = self._links(event)
        for user in (self.person, self.worker):
            with self.subTest(user=user.id), self.assertRaises(AccessError):
                link.with_user(user).read(['visit_id', 'audit_model', 'audit_id'])
        for action in (lambda: link.write({'visit_id': visit.id}), link.unlink,
                       lambda: self.env['liwan.support.visit.audit'].create({})):
            with self.assertRaises(AccessError):
                action()
        self.assertEqual(set(link._fields) - {'id', 'display_name', 'create_uid', 'create_date', 'write_uid', 'write_date'},
                         {'visit_id', 'audit_model', 'audit_id'})

    def test_proof_is_bound_to_one_request_and_original_worker(self):
        visit = self._visit()
        with self._request(visit) as first:
            event = self._event()
            marker = first._liwan_support_audit
            first._liwan_support_audit = replace(marker, worker_user_id=self.person.id)
            with self.assertRaises(AccessError):
                self._event()
        with self._request(user=self.worker) as second:
            second._liwan_support_audit = marker
            with self.assertRaises(AccessError):
                self._event()
        self.assertEqual(self._links(event).visit_id, visit)
        self.assertEqual(len(self._links()), 1)

    def test_unrelated_missing_and_duplicate_event_references_are_refused(self):
        visit = self._visit()
        helper = self.env['liwan.support.visit.audit'].with_user(self.worker)
        with self._request(visit):
            event = self._event()
            missing = self.env['liwan.access.audit'].browse(event.id + 1000000)
            for record in (self.env.company, missing, event):
                with self.subTest(model=record._name, record=record.id), self.assertRaises(AccessError):
                    helper._liwan_link_event(record)
        self.assertEqual(len(self._links()), 1)
        self.assertEqual(self._links(event).visit_id, visit)

    def test_ordinary_audit_failures_do_not_echo_secret_context_or_create_attribution(self):
        secret = 'sentinel-support-audit-secret'
        audit = self.env['liwan.access.audit'].with_user(self.person).with_context(
            token=secret, password=secret, support_visit_id=123,
        )
        with self.assertNoLogs('odoo.sql_db', level='ERROR'), self.assertRaises(ValidationError) as failure:
            audit._liwan_log('support_audit_test', self.env.company, before={'api_token': secret})
        self.assertNotIn(secret, str(failure.exception))
        self.assertFalse(self.env['liwan.access.audit'].search([('action', '=', 'support_audit_test')]))
        self.assertFalse(self._links())
