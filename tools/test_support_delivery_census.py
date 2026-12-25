# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every bell and every mail the addons send to a person says how it keeps Liwan's own account out.

A vendor support account is never a recipient of the customer's workspace. No single guard can enforce that in
`liwan.notify.service._liwan_deliver`: it receives contacts, and a branch administrator may not read the root-homed
account behind one. Each caller therefore leaves support out where it still holds the user records, and this census fails
for a caller that has not declared how it does so.

It is a static scan and not an Odoo test: it has to see every addon, `vendor/` included, and no addon may import another
one (R3, R4). An access whose model it cannot tell counts as a delivery, so a new spelling fails instead of passing.
"""
from __future__ import annotations

import ast
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
ADDON_ROOTS = ('odoo-addons', 'vendor/odoo-addons')
SKIPPED_FOLDERS = {'tests', 'migrations'}

# The methods that put a message in front of a person: (model, method).
DELIVERIES = frozenset({
    ('liwan.notify.service', '_liwan_deliver'),
    ('liwan.notify.mail', '_liwan_send'),
    ('liwan.mail.send', '_liwan_send'),
    ('liwan.outbound.mail', '_liwan_send_after_commit'),
    ('liwan.account.mail', '_liwan_send'),
    ('liwan.account.mail', '_liwan_send_code'),
    ('liwan.account.mail', '_liwan_send_notice'),
    ('liwan.meeting.invitation', '_liwan_send'),
    ('liwan.meeting.minute', '_liwan_notify_partners'),
})
# What reads the vendor support group: a declared exclusion must still name one of these.
SUPPORT_READERS = frozenset({
    '_liwan_is_vendor_support', '_liwan_vendor_support_users', '_liwan_users_with_capability', '_liwan_excluded_user_ids',
    'liwan_core.group_vendor_support',
})
# Calls that give back the same model as they were asked on.
SAME_MODEL = frozenset({'with_company', 'with_context', 'with_user', 'with_env', 'sudo', 'browse', 'filtered'})

AT_SOURCE = 'excluded at the source'      # `guard` names the function that picks the recipients and leaves support out
AT_CALL = 'excluded at the call'          # the calling function itself leaves support out
FORWARDS = 'only forwards'                # its own callers count too, and are declared
NOT_SUPPORT = 'support cannot be there'   # `why` says what makes it impossible, or whom the customer named
OPEN_S1B = 'open in S1b'                  # support can still be reached, or is left out by accident; closed by part S1b


class Declared(NamedTuple):
    way: str
    why: str = ''
    guard: str = ''
    count: int = 1


CUSTOMER_ADDRESS = 'mails the address of a customer record, never an account of the workspace'
OTHER_METHOD = 'another method of the same name, not a delivery to a person: '
ACCOUNT_TARGET = '_liwan_locked_target'
MEETING_FILTER = 'without_vendor_support'

DECLARED = {
    # liwan_core and liwan_api: links, codes and notices of an account to its own holder
    'liwan_core/models/access_service.py::LiwanAccessService._liwan_send_link': Declared(FORWARDS),
    'liwan_core/models/account_mail.py::LiwanAccountMail._liwan_send': Declared(FORWARDS),
    'liwan_core/models/account_mail.py::LiwanAccountMail._liwan_queue': Declared(FORWARDS),
    'liwan_core/models/account_mail.py::LiwanAccountMail._liwan_send_code': Declared(FORWARDS),
    'liwan_core/models/account_mail.py::LiwanAccountMail._liwan_send_notice': Declared(FORWARDS),
    'liwan_core/models/sms_gateway.py::LiwanSmsGateway._liwan_send': Declared(FORWARDS),
    'liwan_platform/models/outbound_mail.py::LiwanPlatformOutboundMail._liwan_send_after_commit': Declared(FORWARDS),
    'liwan_core/models/login_code.py::LiwanLoginCode._liwan_issue': Declared(
        NOT_SUPPORT, 'the code goes to the account that asks for it to sign in or to confirm its mobile; the team account has no '
                     'password to reach that step, and base.user_admin of a non-SaaS workspace signs in with it'),
    'liwan_api/controllers/auth.py::AuthController.verify': Declared(
        NOT_SUPPORT, 'tells an account about its own sign-in with a code; the team account signs in with none'),
    'liwan_api/models/login_throttle.py::LiwanApiLoginThrottle._liwan_notify': Declared(AT_CALL),
    'liwan_core/models/access_service.py::LiwanAccessService._liwan_invite_account': Declared(
        NOT_SUPPORT, 'invites a person as an employee of the customer: a new account, or one whose invitation was cancelled'),
    'liwan_core/models/access_service.py::LiwanAccessService._liwan_resend_invitation': Declared(AT_SOURCE, guard=ACCOUNT_TARGET),
    'liwan_core/models/access_service.py::LiwanAccessService._liwan_change_invitation_login': Declared(AT_SOURCE, guard=ACCOUNT_TARGET),
    'liwan_core/models/access_service.py::LiwanAccessService._liwan_send_reset_link': Declared(AT_SOURCE, guard=ACCOUNT_TARGET),
    'liwan_core/models/access_service.py::LiwanAccessService._liwan_reactivate_user': Declared(AT_SOURCE, guard=ACCOUNT_TARGET),
    'liwan_core/models/access_service.py::LiwanAccessService._liwan_request_password_reset': Declared(AT_CALL),
    # liwan_notify
    'liwan_notify/models/notify_mail.py::LiwanNotifyMail._liwan_send': Declared(FORWARDS),
    'liwan_notify/models/storage_limit_notification.py::LiwanNotifyStorageLimit._liwan_warn': Declared(
        AT_SOURCE, guard='_liwan_administrators', count=2),
    'liwan_notify/models/user_membership_notification.py::LiwanNotifyMembershipService._liwan_membership_changed': Declared(
        AT_SOURCE, 'the person added or removed is never support either: the membership operations refuse it',
        guard='_liwan_membership_reader_partners', count=2),
    'liwan_notify/models/user_access_notification.py::LiwanNotifyAccessService._liwan_access_changed': Declared(
        NOT_SUPPORT, 'support holds no role assignment, and the access operations that call this refuse it'),
    'liwan_notify/models/tenant_export_notification.py::LiwanNotifyTenantExport._liwan_notify_outcome': Declared(
        NOT_SUPPORT, 'the requester holds tenant.export, which only the customer administrator role grants'),
    'liwan_notify/controllers/mail_domain.py::MailDomainController.test_send': Declared(
        NOT_SUPPORT, 'mails the caller, who holds mail.domain.manage, which the support role does not'),
    # liwan_operations, on the reviewers liwan_approval_service resolves
    'liwan_operations/models/notification_types.py::LiwanOperationsNotificationDelivery._notify_current_reviewers': Declared(
        AT_SOURCE, guard='_operations_eligible_reviewers'),
    'liwan_operations/models/notification_types.py::LiwanOperationsNotificationDelivery._notify_requester': Declared(AT_CALL),
    # projects, tasks and meetings
    'liwan_pmo/models/task_notifications.py::ProjectTaskNotifications._liwan_create_notification': Declared(FORWARDS),
    'liwan_pmo/models/task_notifications.py::ProjectTaskNotifications._liwan_create_digest_notification': Declared(FORWARDS),
    'liwan_pmo/models/task_notifications.py::ProjectTaskNotifications._liwan_emit_assignment_notifications': Declared(
        AT_SOURCE, guard='_liwan_internal_users'),
    'liwan_pmo/models/task_notifications.py::ProjectTaskNotifications._liwan_emit_comment_notification': Declared(
        AT_SOURCE, guard='_liwan_internal_users', count=2),
    'liwan_pmo/models/task_notifications.py::ProjectTaskNotifications._liwan_run_deadline_notifications_for_company': Declared(
        AT_SOURCE, guard='_liwan_internal_users'),
    'liwan_pmo/models/task_notifications.py::ProjectTaskNotifications._liwan_emit_completion_notice': Declared(AT_CALL),
    'liwan_pmo/models/task_notifications.py::ProjectTaskNotifications._liwan_run_overdue_digest': Declared(AT_CALL),
    'liwan_pmo/models/project_project_notifications.py::ProjectCharterNotifications._liwan_deliver_charter': Declared(AT_CALL),
    'liwan_pmo/models/project_change_notifications.py::ProjectChangeNotifications._liwan_deliver_change': Declared(AT_CALL),
    'liwan_tasks/models/my_task_service.py::LiwanMyTaskService._notify_assigned': Declared(AT_CALL),
    'liwan_meetings/models/meeting_minute_reminders.py::LiwanMeetingMinuteReminders._liwan_notify_partners': Declared(
        AT_SOURCE, guard=MEETING_FILTER),
    'liwan_meetings/models/meeting_minute_reminders.py::LiwanMeetingMinuteReminders._liwan_run_meeting_reminders': Declared(
        AT_SOURCE, guard=MEETING_FILTER, count=2),
    'liwan_meetings/models/meeting_minute.py::LiwanMeetingMinute.create': Declared(AT_SOURCE, guard=MEETING_FILTER),
    'liwan_meetings/models/meeting_minute.py::LiwanMeetingMinute._liwan_write_with_effects': Declared(AT_SOURCE, guard=MEETING_FILTER, count=3),
    'liwan_meetings/controllers/meetings.py::MeetingController.create_resolution': Declared(AT_SOURCE, guard=MEETING_FILTER),
    'liwan_meetings/models/meeting_series.py::LiwanMeetingSeries.action_generate_occurrences': Declared(
        AT_SOURCE, guard=MEETING_FILTER, count=2),
    'liwan_meetings/models/meeting_minute_calendar.py::LiwanMeetingMinuteCalendar.action_schedule_calendar_event': Declared(
        AT_SOURCE, guard=MEETING_FILTER),
    'liwan_meetings/models/meeting_minute_calendar.py::LiwanMeetingMinuteCalendar._liwan_sync_calendar': Declared(
        AT_SOURCE, guard=MEETING_FILTER, count=2),
    'liwan_meetings/models/meeting_invitation.py::LiwanMeetingInvitation._liwan_send': Declared(AT_SOURCE, guard=MEETING_FILTER),
    'liwan_meetings_pmo/models/meeting_convert.py::LiwanMeetingResolutionConvert.action_convert_to_task': Declared(
        AT_SOURCE, guard=MEETING_FILTER),
    # liwan_hr
    'liwan_hr/models/hr_plan_run.py::LiwanHrPlanRun._liwan_notify_step_assignees': Declared(AT_CALL),
    'liwan_hr/models/insurance_plan.py::LiwanHrInsurancePlan._liwan_alert_company': Declared(
        AT_SOURCE, guard='_liwan_alert_recipients'),
    'liwan_hr/models/hr_leave.py::HrLeave._liwan_notify_approvers': Declared(
        AT_SOURCE, 'HR approvers when there is no direct manager come from _liwan_hr_approvers, which leaves support out too',
        guard='_liwan_direct_manager'),
    'liwan_hr/models/hr_leave.py::HrLeave._liwan_notify_decision': Declared(
        NOT_SUPPORT, 'tells the account of an employee, and linking one to a support account is refused. The stock employee of '
                     'base.user_admin on a non-SaaS workspace is the known exception (decided to leave)'),
    'liwan_hr/models/hr_warning.py::LiwanHrWarning._liwan_notify_employee': Declared(
        NOT_SUPPORT, 'tells the warned employee, whose account cannot be a support one; same known exception as the leave decision'),
    'liwan_hr/models/hr_payslip.py::HrPayslip._liwan_queue_payslip_mail': Declared(
        NOT_SUPPORT, 'mails the private address on file of an employee who left'),
    # money and customers
    'liwan_finance/models/notification_types.py::notify_hold': Declared(
        AT_CALL, 'the author of the schedule is added after the holders; support holds no finance permission to write one'),
    'liwan_finance/models/zatca_expiry_alerts.py::LiwanFinanceZatcaExpiryAlerts._liwan_alert_company': Declared(AT_CALL),
    'liwan_finance/models/payment_reminder.py::LiwanFinancePaymentReminder._liwan_send_reminder': Declared(
        NOT_SUPPORT, CUSTOMER_ADDRESS),
    'liwan_sales/models/customer_answer.py::LiwanSalesAnswer._liwan_notify_salesperson': Declared(AT_CALL),
    'liwan_sales/models/quotation_document.py::LiwanSalesDocument._liwan_mail': Declared(NOT_SUPPORT, CUSTOMER_ADDRESS),
    'liwan_subscriptions/models/subscription_notice.py::LiwanSubscriptionNotices._liwan_notify_team': Declared(
        AT_SOURCE, 'the seller is added to the holders, and reads subscriptions, which support does not', guard='_liwan_team'),
    'liwan_subscriptions/models/subscription_notice.py::LiwanSubscriptionNotices._liwan_mail_team': Declared(
        AT_SOURCE, 'takes the users _liwan_notify_team rang', guard='_liwan_team'),
    'liwan_subscriptions/models/subscription_notice.py::LiwanSubscriptionNotices._liwan_notify_seller': Declared(
        NOT_SUPPORT, 'the seller must read subscriptions, and support holds no subscriptions permission'),
    'liwan_subscriptions/models/subscription_notice.py::LiwanSubscriptionNotices._liwan_notify_customer': Declared(
        NOT_SUPPORT, CUSTOMER_ADDRESS),
    # inbox and integrations
    'liwan_inbox/models/channel_health.py::LiwanInboxChannelHealth._liwan_bell_managers': Declared(
        AT_SOURCE, guard='_liwan_managers'),
    'liwan_inbox/models/conversation_automation.py::LiwanInboxConversationAutomation._liwan_notify_assigned': Declared(
        NOT_SUPPORT, 'an assignee replies to conversations, a permission the support role does not hold'),
    'liwan_inbox/models/conversation_automation.py::LiwanInboxConversationAutomation._liwan_alert': Declared(
        NOT_SUPPORT, 'the agents reply to conversations, a permission the support role does not hold'),
    'liwan_integrations_notify/models/endpoint_disabled.py::LiwanIntegrationsEndpointDisabled._liwan_notify_endpoint_disabled':
        Declared(AT_CALL),
    # part S1b: these files are its own to close
    'liwan_ai_notify/models/limit_warning.py::LiwanAiLimitAudit._liwan_deliver_warnings': Declared(
        OPEN_S1B, 'support is left out only because it holds the settings group by implication, not as a direct member'),
    'liwan_crm/models/crm_lead_flow.py::CrmLeadFlow._liwan_notify_assigned': Declared(
        OPEN_S1B, 'tells the owner of an opportunity without asking whether it is support'),
    'liwan_crm/models/crm_lead_flow.py::CrmLeadFlow._liwan_notify_managers': Declared(
        OPEN_S1B, 'tells whoever may assign opportunities, chosen without the shared helper'),
    'liwan_crm/models/followup.py::LiwanCrmFollowup._liwan_ring': Declared(
        OPEN_S1B, 'tells the owner of an opportunity without asking whether it is support'),
    'liwan_helpdesk/models/helpdesk_service.py::LiwanHelpdeskService._liwan_notify': Declared(
        OPEN_S1B, 'tells the assignee, and the assignee check accepts any internal user of the company'),
    'liwan_helpdesk/models/helpdesk_cron.py::LiwanHelpdeskCron._liwan_close_ticket': Declared(
        OPEN_S1B, 'tells the assignee and the requester of a ticket without asking whether they are support'),
    'liwan_helpdesk/models/helpdesk_service.py::LiwanHelpdeskService._liwan_mail_customer': Declared(NOT_SUPPORT, CUSTOMER_ADDRESS),
    'liwan_telephony/models/telephony_report_schedule.py::LiwanOSTelephonyReportSchedule._liwan_queue_due': Declared(
        OPEN_S1B, 'mails the named recipients, and the recipient check accepts any reader of the reports'),
    # same name, other method
    'liwan_inbox/models/message_outbox.py::LiwanInboxMessageOutbox._liwan_run_outbox': Declared(
        NOT_SUPPORT, OTHER_METHOD + 'hands a customer message to its channel'),
    'liwan_integrations_sa/models/message.py::LiwanIntegrationMessage._liwan_run_outbox': Declared(
        NOT_SUPPORT, OTHER_METHOD + 'hands a message to its provider'),
    'liwan_inventory_sales/controllers/order_deliveries.py::SalesOrderDeliveriesController.create_order_delivery': Declared(
        NOT_SUPPORT, OTHER_METHOD + 'delivers the goods of an order'),
    'liwan_sales/controllers/orders.py::SalesOrdersController.send_order': Declared(
        NOT_SUPPORT, OTHER_METHOD + 'sends a quotation, whose mail goes through _liwan_mail'),
}


class Site(NamedTuple):
    """One access to a watched method: the declaration key of the function it is in, and that function's model."""

    key: str
    method: str


class Function(NamedTuple):
    key: str
    name: str
    model: str | None
    node: ast.AST


def constants(tree):
    """The module's plain string constants, for `_inherit = MODEL` and `self.env[MODEL]`."""
    return {
        target.id: node.value.value
        for node in tree.body if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
        for target in node.targets if isinstance(target, ast.Name) and isinstance(node.value.value, str)
    }


def text(node, known):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return known.get(node.id) if isinstance(node, ast.Name) else None


def class_model(node, known):
    """The model a class defines or extends: its `_name`, else a single `_inherit`; None when it is not written plainly."""
    written = {
        target.id: text(item.value, known)
        for item in node.body if isinstance(item, ast.Assign)
        for target in item.targets if isinstance(target, ast.Name)
    }
    return written.get('_name') or written.get('_inherit')


def functions(tree, rel, known):
    """Every outermost function of a module; what is nested in one belongs to it."""
    def walk(nodes, prefix, model):
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield Function(f'{rel}::{prefix}{node.name}', node.name, model, node)
            elif isinstance(node, ast.ClassDef):
                yield from walk(node.body, f'{prefix}{node.name}.', class_model(node, known))
    return list(walk(tree.body, '', None))


def receiver_model(node, function, known):
    """The model a method is asked on, or None when the source does not say it plainly."""
    while isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in SAME_MODEL:
        node = node.func.value
    if isinstance(node, ast.Subscript):
        base = node.value
        is_env = (isinstance(base, ast.Attribute) and base.attr == 'env') or (isinstance(base, ast.Name) and base.id == 'env')
        return text(node.slice, known) if is_env else None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'super':
        return function.model
    if not isinstance(node, ast.Name):
        return None
    if node.id in ('self', 'cls'):
        return function.model
    bound = [item for item in ast.walk(function.node) if isinstance(item, ast.Name) and item.id == node.id
             and isinstance(item.ctx, ast.Store)]
    values = [item.value for item in ast.walk(function.node) if isinstance(item, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == node.id for target in item.targets)]
    models = {receiver_model(value, function, known) for value in values
              if not any(isinstance(part, ast.Name) and part.id == node.id for part in ast.walk(value))}
    return models.pop() if len(models) == 1 and len(bound) == len(values) else None


def addon_modules(root):
    """(path inside its addons folder, syntax tree) of every shipped Python file of every addon."""
    for folder in ADDON_ROOTS:
        base = root / folder
        for path in sorted(base.rglob('*.py')):
            rel = path.relative_to(base)
            if not SKIPPED_FOLDERS & set(rel.parts):
                yield rel.as_posix(), ast.parse(path.read_text(encoding='utf-8'))


def census(root, declared):
    """``(sites, functions)``: the watched accesses of the addons under ROOT, and every function by its key."""
    modules = [(tree, constants(tree), rel) for rel, tree in addon_modules(root)]
    known_functions = {}
    for tree, known, rel in modules:
        for function in functions(tree, rel, known):
            known_functions.setdefault(function.key, (function, known))
    watched = set(DELIVERIES)
    for key, item in declared.items():
        if item.way == FORWARDS and key in known_functions:
            function = known_functions[key][0]
            watched.add((function.model, function.name))
    names = {name for _model, name in watched}
    sites = []
    for key, (function, known) in known_functions.items():
        for node in ast.walk(function.node):
            if isinstance(node, ast.Attribute) and node.attr in names and isinstance(node.ctx, ast.Load):
                model = receiver_model(node.value, function, known)
                if model is None or (model, node.attr) in watched or (None, node.attr) in watched:
                    sites.append(Site(key, node.attr))
    return sites, {key: function for key, (function, _known) in known_functions.items()}


def names_support(function):
    """Whether a function still reads the vendor support group."""
    return any(
        (isinstance(node, ast.Attribute) and node.attr in SUPPORT_READERS)
        or (isinstance(node, ast.Constant) and node.value in SUPPORT_READERS)
        for node in ast.walk(function.node)
    )


def problems(root, declared):
    sites, known_functions = census(root, declared)
    found = Counter(site.key for site in sites)
    excluding = {function.name for function in known_functions.values() if names_support(function)}
    result = []
    for key, count in sorted(found.items()):
        if key not in declared:
            result.append(f'{key}: delivers to a person and does not declare how it leaves vendor support out')
        elif declared[key].count != count:
            result.append(f'{key}: {count} deliveries, {declared[key].count} declared')
    for key, item in sorted(declared.items()):
        if key not in found:
            result.append(f'{key}: stale declaration, it delivers nothing now')
        elif item.way == AT_CALL and not names_support(known_functions[key]):
            result.append(f'{key}: declared "{AT_CALL}" and no longer reads the support group')
        elif item.way == AT_SOURCE and item.guard not in excluding:
            result.append(f'{key}: its source {item.guard or "(none named)"} does not read the support group')
        elif item.way in (NOT_SUPPORT, OPEN_S1B) and not item.why:
            result.append(f'{key}: declared "{item.way}" without a reason')
    return result


class SupportDeliveryCensusTest(unittest.TestCase):
    maxDiff = None

    def test_every_delivery_declares_how_it_leaves_vendor_support_out(self):
        self.assertEqual(problems(ROOT, DECLARED), [])

    def check(self, source, declared, folder='odoo-addons'):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / folder / 'liwan_probe' / 'models' / 'probe.py'
            path.parent.mkdir(parents=True)
            path.write_text(source, encoding='utf-8')
            return problems(Path(directory), declared)

    def test_a_new_undeclared_delivery_fails_however_it_is_written(self):
        spellings = {
            'direct': "self.env['liwan.notify.service']._liwan_deliver('m', 1, 'k', user.partner_id, 'b')",
            'chained': "self.env['liwan.notify.service'].with_company(self.company_id)._liwan_deliver('m', 1, 'k', partner, 'b')",
            'constant': "self.env[SERVICE]._liwan_deliver('m', 1, 'k', partner, 'b')",
            'variable': "notify = self.env['liwan.notify.service']\n        notify._liwan_deliver('m', 1, 'k', partner, 'b')",
            'passed on': "self.run(self.env['liwan.notify.service']._liwan_deliver)",
            'unknown receiver': "self._bell()._liwan_deliver('m', 1, 'k', partner, 'b')",
            'mail': "self.env['liwan.notify.mail']._liwan_send(user, 's', 'k', ())",
        }
        for name, line in spellings.items():
            for folder in ADDON_ROOTS:
                with self.subTest(spelling=name, folder=folder):
                    source = f"SERVICE = 'liwan.notify.service'\nclass Probe:\n    _inherit = 'probe'\n    def ring(self):\n        {line}\n"
                    (problem,) = self.check(source, {}, folder)
                    self.assertIn('Probe.ring: delivers to a person and does not declare', problem)

    def test_another_model_with_a_method_of_that_name_is_no_delivery(self):
        source = "class Probe:\n    def push(self):\n        self.env['liwan.integration.webhook']._liwan_send('u', 'b', ())\n"
        self.assertEqual(self.check(source, {}), [])

    def test_the_callers_of_a_wrapper_that_only_forwards_count(self):
        source = (
            "class Probe:\n    _inherit = 'probe'\n"
            "    def tell(self, partner):\n        self.env['liwan.notify.service']._liwan_deliver('m', 1, 'k', partner, 'b')\n"
            "    def ring(self, partner):\n        self.tell(partner)\n"
        )
        declared = {'liwan_probe/models/probe.py::Probe.tell': Declared(FORWARDS)}
        (problem,) = self.check(source, declared)
        self.assertIn('Probe.ring: delivers to a person', problem)

    def test_a_stale_or_untrue_declaration_fails(self):
        key = 'liwan_probe/models/probe.py::Probe.ring'
        ring = "class Probe:\n    def ring(self):\n        self.env['liwan.notify.service']._liwan_deliver('m', 1, 'k', p, 'b')\n"
        cases = (
            ('class Probe:\n    def ring(self):\n        return None\n', Declared(AT_CALL), 'stale declaration'),
            ('X = 1\n', Declared(NOT_SUPPORT, 'gone'), 'stale declaration'),
            (ring, Declared(AT_CALL), 'no longer reads the support group'),
            (ring, Declared(AT_SOURCE, guard='_team'), 'its source _team does not read the support group'),
            (ring, Declared(NOT_SUPPORT), 'without a reason'),
            (ring, Declared(NOT_SUPPORT, 'why', count=2), '1 deliveries, 2 declared'),
        )
        for source, declaration, expected in cases:
            with self.subTest(expected=expected, way=declaration.way):
                (problem,) = self.check(source, {key: declaration})
                self.assertIn(expected, problem)


if __name__ == '__main__':
    unittest.main()
