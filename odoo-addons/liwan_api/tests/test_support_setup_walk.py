# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanApiCase
from .support_settings import PASSWORD, SupportApprovalAsserts, open_support_access
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

MORNING = {'dayofweek': '0', 'day_period': 'morning', 'hour_from': 8, 'hour_to': 12, 'week_type': None}
STEP = {'summary': 'Prepare the desk', 'responsible_type': 'manager', 'delay_count': 0, 'delay_unit': 'days', 'delay_from': 'before_plan_date'}
GOSI_RATE = {
    'branch': 'annuities', 'nationality_class': 'gcc', 'date_from': '2026-01-01',
    'employee_rate': 9, 'employer_rate': 9, 'wage_min': 1500, 'wage_max': 45000,
}


def revised(**values):
    """A settings body that sends VALUES at the revision the page read."""
    return lambda state: {**values, 'revision': state['revision']}


def wrapped(**values):
    return lambda state: {'values': values, 'revision': state['revision']}


def merged(*names, **values):
    """A settings body of a route that takes the whole policy: NAMES as the page read them, then VALUES."""
    return lambda state: {**{name: state[name] for name in names}, **values, 'revision': state['revision']}


# The settings pages support saves, ``(addon, path, body)``: what each holds beside its approval settings.
SETTINGS_STEPS = (
    ('liwan_api', '/api/v1/admin/branding', lambda state: {'primary_color': '#0055ff'}),
    ('liwan_api', '/api/v1/admin/company', lambda state: {'city': 'Riyadh'}),
    ('liwan_hr', '/api/v1/hr/insurance/settings', merged(
        'insurance_visibility', 'insurance_require_dependent_id', insurance_expiry_alert_days=45,
    )),
    ('liwan_hr', '/api/v1/hr/payroll/settings', revised(day_divisor=28)),
    ('liwan_hr', '/api/v1/hr/shifts/settings', revised(day_reference='user')),
    ('liwan_hr', '/api/v1/hr/warnings/settings', merged(
        'warnings_issued_by', 'warnings_employee_acknowledgement', warnings_escalation_window_months=24,
    )),
    ('liwan_hr', '/api/v1/hr/leave/settings', merged('cancellation_policy')),
    ('liwan_hr', '/api/v1/hr/expenses/settings', merged('claim_approval', 'receipt_required', 'custody')),
    ('liwan_pmo', '/api/v1/settings/projects', lambda state: {
        'require_end_date_on_create': False, 'deadline_reminders_days_before': 3, 'close_with_open_tasks': 'allow_with_warning',
        'baseline_gate': 'off', 'default_stages': [{'name': 'To do', 'fold': False}, {'name': 'Done', 'fold': True}],
    }),
    ('liwan_sales', '/api/v1/sales/settings', revised(
        validity_days=20, default_terms='Net 30', customer_answer='none', acceptance_confirms=True, answered_resend='refuse',
        signature_methods='draw',
    )),
    ('liwan_purchase', '/api/v1/purchase/settings', revised(receipt_mode='manual')),
    ('liwan_queue', '/api/v1/queue/settings', revised(recall_limit=4)),
    ('liwan_inventory', '/api/v1/inventory/settings', revised(negative_stock='allow')),
    ('liwan_inbox', '/api/v1/settings/inbox', lambda state: {'auto_close_hours': 24, 'retention_months': 36}),
    ('liwan_meetings', '/api/v1/meetings/settings', wrapped(reminder_hours=48, reference_prefix='MOM')),
    ('liwan_chat', '/api/v1/chat/settings', wrapped(message_delete_mode='permanent')),
    ('liwan_appointments', '/api/v1/appointments/settings', revised(min_notice_hours=3)),
    ('liwan_crm', '/api/v1/crm/settings', wrapped(followup_attempts=5, distribution_mode='manual')),
    ('liwan_helpdesk', '/api/v1/helpdesk/settings', merged('visibility', preset='public_sector', reopen_days=9)),
    ('liwan_telephony', '/api/v1/telephony/settings', lambda state: {
        name: state[name] for name in ('recordingPolicy', 'recordingAnnouncement', 'recordingRetentionDays')
    }),
    ('liwan_ai', '/api/v1/ai/settings', merged('provider_mode', 'external_send', input_tokens_per_run=50_000)),
)
# What support enters to make the applications usable, ``(addon, path, body)``: none of it names an approver.
SETUP_STEPS = (
    ('liwan_hr', '/api/v1/hr/departments', {'name': 'Operations desk'}),
    ('liwan_hr', '/api/v1/hr/employees', {'name': 'First employee', 'work_email': 'first.employee@example.com'}),
    ('liwan_hr', '/api/v1/hr/recruitment/jobs', {'name': 'Accountant'}),
    ('liwan_hr', '/api/v1/hr/assets/categories', {'name': 'Phones'}),
    ('liwan_hr', '/api/v1/hr/expenses/categories', {'name': 'Gifts'}),
    ('liwan_hr', '/api/v1/hr/insurance/providers', {'name': 'Tawuniya setup'}),
    ('liwan_hr', '/api/v1/hr/warning-types', {'name': 'Safety breach setup', 'severity': 25}),
    ('liwan_hr', '/api/v1/hr/shifts/schedules', {'name': 'Morning', 'tz': 'UTC', 'two_weeks': False, 'attendances': [MORNING]}),
    ('liwan_hr', '/api/v1/hr/onboarding/plans', {'name': 'Onboarding', 'steps': [STEP]}),
    ('liwan_hr', '/api/v1/hr/offboarding/plans', {'name': 'Offboarding', 'steps': [STEP]}),
    ('liwan_hr', '/api/v1/hr/payroll/bank-profiles', {
        'name': 'Bank file', 'kind': 'bank', 'columns': [{'source': 'iban', 'label': 'IBAN'}],
    }),
    ('liwan_hr', '/api/v1/hr/payroll/gosi-rates', GOSI_RATE),
    ('liwan_pmo', '/api/v1/projects', {'name': 'First project'}),
    ('liwan_pmo', '/api/v1/pmo/change-categories', {'name': 'Regulatory', 'sequence': 60}),
    ('liwan_pmo', '/api/v1/project-charter/catalogs/owning-units', {'name': 'Ops', 'sequence': 5}),
    ('liwan_sales', '/api/v1/products', {'name': 'Consulting', 'type': 'service'}),
    ('liwan_sales', '/api/v1/sales/templates', {
        'name': 'Standard offer', 'validity_days': 14, 'terms': 'Net 14', 'lines': [{'kind': 'note', 'name': 'Delivery within a week'}],
    }),
    ('liwan_inbox', '/api/v1/inbox/departments', {'name': 'Complaints', 'member_ids': [], 'assignment_policy': None}),
    ('liwan_inbox', '/api/v1/inbox/tags', {'name': 'Urgent'}),
    ('liwan_inbox', '/api/v1/inbox/canned-replies', {'shortcut': 'thanks', 'body': 'Thank you!'}),
    ('liwan_meetings', '/api/v1/meetings', {'name': 'Kick-off', 'meeting_date': '2030-01-07'}),
    ('liwan_appointments', '/api/v1/appointments/reasons', {'kind': 'visit', 'name': 'Follow-up'}),
    ('liwan_appointments', '/api/v1/appointments/types', {'name': 'Visit'}),
    ('liwan_appointments', '/api/v1/appointments/resources', {'name': 'Room 1'}),
    ('liwan_crm', '/api/v1/crm/sources', {'name': 'Riyadh exhibition'}),
    ('liwan_helpdesk', '/api/v1/helpdesk/settings/teams', {'name': 'First line', 'member_ids': [], 'leader_id': None}),
    ('liwan_helpdesk', '/api/v1/helpdesk/settings/tags', {'name': 'Hardware'}),
)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportSetupWalk(SupportApprovalAsserts, LiwanApiCase):
    """The vendor's team prepares a workspace: with the approval switch off, only the approval settings are closed to it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        open_support_access(cls.env)
        cls.installed = cls.env['ir.module.module']._installed()
        cls.support = new_test_user(
            cls.env, login='setup_walk_support', password=PASSWORD, groups='liwan_core.group_vendor_support',
            company_id=cls.env.company.id, company_ids=[Command.set(cls.env.company.ids)],
        )

    def setUp(self):
        super().setUp()
        self.authenticate(self.support.login, PASSWORD)

    def of_installed(self, steps):
        return [step for step in steps if step[0] in self.installed]

    def test_support_with_the_switch_off_completes_every_other_setup_step(self):
        self.assertFalse(self.env.company.liwan_support_approval_settings)
        for _addon, path, body in self.of_installed(SETTINGS_STEPS):
            with self.subTest(settings=path):
                state = self.api('GET', path)
                self.assertEqual(state.status_code, 200, state.text)
                payload = body(state.json())
                saved = self.api('PATCH', path, payload)
                self.assertEqual(saved.status_code, 200, saved.text)
        for _addon, path, body in self.of_installed(SETUP_STEPS):
            with self.subTest(create=path):
                created = self.api('POST', path, body)
                self.assertIn(created.status_code, (200, 201), created.text)
        recorded = self.api('PUT', '/api/v1/setup/progress', {'step': 'company', 'outcome': 'done'})
        self.assertEqual(recorded.status_code, 200, recorded.text)
        self.assertFalse(self.support_entries())

    def test_support_with_the_switch_off_adds_a_branch(self):
        """Every application adds its own rows for the new company: that runs as the installer, not as support."""
        profile = self.env.ref('liwan_platform.tenant_profile')
        # Fixture-only conversion: a customer's own server is where the administrator adds branches.
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode='non_saas', entitlement_source='local_policy', valid_until=NULL "
            "WHERE id=%s", [profile.id],
        )
        profile.invalidate_recordset()
        profile.with_context(**{OPERATOR_CONTEXT: True}).write({'features': {**profile.features, 'branches.extra_limit': 5}})
        created = self.api('POST', '/api/v1/admin/branches', {'name': 'Second branch'})
        self.assertEqual(created.status_code, 200, created.text)
        self.assertFalse(self.support_entries())

    def test_the_walk_covers_every_settings_page_support_may_save(self):
        """A settings route that is not in the walk is closed to support by its capability, whatever the switch says."""
        walked = {path for _addon, path, _body in self.of_installed(SETTINGS_STEPS)}
        paths = {
            rule.rule for rule in self.env['ir.http'].routing_map().iter_rules()
            if rule.rule.startswith('/api/v1/') and rule.rule.endswith('/settings') and '<' not in rule.rule
            and 'PATCH' in rule.methods
        }
        # The routing map is really read: every installed settings page of the walk is found in it.
        self.assertLessEqual({path for path in walked if path.endswith('/settings')}, paths)
        for path in sorted(paths - walked):
            with self.subTest(path=path):
                answer = self.api('PATCH', path, {})
                self.assertEqual((answer.status_code, answer.json()['code']), (403, 'forbidden'), answer.text)
