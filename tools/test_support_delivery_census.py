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
from collections import Counter, defaultdict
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
    # Stock senders, whatever model they are asked on.
    (None, 'message_notify'),
    (None, 'send_mail'),
    (None, 'activity_schedule'),
})
# Rows a person receives without any of those methods. Only a receiver known to be the model counts: everything has a `create`.
DIRECT_ROWS = frozenset({('mail.mail', 'create'), ('mail.notification', 'create'), ('sms.sms', 'create')})
# The values that make a row a bell or a mail that leaves (stock mail without a kind is cancelled), whatever writes them.
DELIVERY_FIELDS = frozenset({'liwan_notification', 'liwan_kind'})
# Methods of ours that answer another model than the one they are asked on.
ANSWERS = {'_liwan_outbox': 'mail.mail'}
# What reads the vendor support group: a declared exclusion must still name one of these.
SUPPORT_READERS = frozenset({
    '_liwan_is_vendor_support', '_liwan_vendor_support_users', '_liwan_users_with_capability', '_liwan_excluded_user_ids',
    'liwan_core.group_vendor_support',
})
# Calls that give back the same model as they were asked on.
SAME_MODEL = frozenset({'with_company', 'with_context', 'with_user', 'with_env', 'sudo', 'browse', 'filtered'})

# `guard` names the function that leaves support out. The caller or a function it calls asks it, in the same file; any other
# shape (another file, recipients handed in as arguments) names the guard's file in `where`.
AT_SOURCE = 'excluded at the source'
AT_CALL = 'excluded at the call'          # the calling function itself leaves support out
FORWARDS = 'only forwards'                # its own callers count too, and are declared
NOT_SUPPORT = 'support cannot be there'   # `why` says what makes it impossible, or whom the customer named


class Declared(NamedTuple):
    way: str
    why: str = ''
    guard: str = ''
    where: str = ''
    count: int = 1


CUSTOMER_ADDRESS = 'mails the address of a customer record, never an account of the workspace'
OTHER_METHOD = 'another method of the same name, not a delivery to a person: '
ACCOUNT_TARGET = '_liwan_locked_target'
MEETING_FILTER = 'without_vendor_support'
MEETING_FILE = 'liwan_meetings/models/support_recipients.py'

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
    'liwan_notify/models/mail_mail.py::LiwanMailMail.create': Declared(
        FORWARDS, 'only rejects forged restore-quarantine markers, then forwards unchanged recipient values to stock create'),
    'liwan_notify/models/notify_service.py::LiwanNotifyService._liwan_deliver': Declared(FORWARDS, count=2),
    'liwan_notify/models/mail_send.py::LiwanMailSend._liwan_send': Declared(FORWARDS, count=2),
    'liwan_notify/models/notify_mail.py::LiwanNotifyMail._liwan_send': Declared(FORWARDS),
    'liwan_notify/models/storage_limit_notification.py::LiwanNotifyStorageLimit._liwan_warn': Declared(
        AT_SOURCE, guard='_liwan_administrators', count=2),
    'liwan_notify/models/user_membership_notification.py::LiwanNotifyMembershipService._liwan_membership_changed': Declared(
        AT_SOURCE, 'the person added or removed is never support either: the membership operations refuse it',
        guard='_liwan_membership_reader_partners', count=2),
    'liwan_notify/models/user_access_notification.py::LiwanNotifyAccessService._liwan_access_changed': Declared(
        NOT_SUPPORT, 'support holds no role assignment, and the access operations that call this refuse it'),
    'liwan_notify/models/support_approval_notification.py::LiwanNotifySupportService._liwan_tell_root_administrators': Declared(
        AT_SOURCE, guard='_liwan_root_administrators'),
    'liwan_notify/models/tenant_export_notification.py::LiwanNotifyTenantExport._liwan_notify_outcome': Declared(
        NOT_SUPPORT, 'the requester holds tenant.export, which only the customer administrator role grants'),
    'liwan_notify/controllers/mail_domain.py::MailDomainController.test_send': Declared(
        NOT_SUPPORT, 'mails the caller, who holds mail.domain.manage, which the support role does not'),
    'liwan_notify/controllers/message_templates.py::MessageTemplateController._send_email_test': Declared(
        NOT_SUPPORT, 'mails the caller, who holds mail.templates.manage, which the support role does not'),
    # liwan_operations, on the reviewers liwan_approval_service resolves
    'liwan_operations/models/notification_types.py::LiwanOperationsNotificationDelivery._notify_current_reviewers': Declared(
        AT_SOURCE, guard='_operations_eligible_reviewers', where='liwan_approval_service/models/operation_request.py'),
    'liwan_operations/models/notification_types.py::LiwanOperationsNotificationDelivery._notify_requester': Declared(AT_CALL),
    'base_tier_validation/models/tier_review.py::TierReview._schedule_review_reminder_activity': Declared(
        AT_SOURCE, 'the engine reminds the reviewers LiwanOS resolved for the stage',
        guard='_operations_eligible_reviewers', where='liwan_approval_service/models/operation_request.py'),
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
        AT_SOURCE, guard=MEETING_FILTER, where=MEETING_FILE),
    'liwan_meetings/models/meeting_minute_reminders.py::LiwanMeetingMinuteReminders._liwan_run_meeting_reminders': Declared(
        AT_SOURCE, guard=MEETING_FILTER, where=MEETING_FILE, count=2),
    'liwan_meetings/models/meeting_minute.py::LiwanMeetingMinute.create': Declared(AT_SOURCE, guard=MEETING_FILTER, where=MEETING_FILE),
    'liwan_meetings/models/meeting_minute.py::LiwanMeetingMinute._liwan_write_with_effects': Declared(AT_SOURCE, guard=MEETING_FILTER, where=MEETING_FILE, count=3),
    'liwan_meetings/controllers/meetings.py::MeetingController.create_resolution': Declared(AT_SOURCE, guard=MEETING_FILTER, where=MEETING_FILE),
    'liwan_meetings/models/meeting_series.py::LiwanMeetingSeries.action_generate_occurrences': Declared(
        AT_SOURCE, guard=MEETING_FILTER, where=MEETING_FILE, count=2),
    'liwan_meetings/models/meeting_minute_calendar.py::LiwanMeetingMinuteCalendar.action_schedule_calendar_event': Declared(
        AT_SOURCE, guard=MEETING_FILTER, where=MEETING_FILE),
    'liwan_meetings/models/meeting_minute_calendar.py::LiwanMeetingMinuteCalendar._liwan_sync_calendar': Declared(
        AT_SOURCE, guard=MEETING_FILTER, where=MEETING_FILE, count=2),
    'liwan_meetings/models/meeting_invitation.py::LiwanMeetingInvitation._liwan_send': Declared(AT_SOURCE, guard=MEETING_FILTER, where=MEETING_FILE),
    'liwan_meetings_pmo/models/meeting_convert.py::LiwanMeetingResolutionConvert.action_convert_to_task': Declared(
        AT_SOURCE, guard=MEETING_FILTER, where=MEETING_FILE),
    # liwan_hr
    'liwan_hr/models/hr_plan_run.py::LiwanHrPlanRun._liwan_notify_step_assignees': Declared(AT_CALL),
    'liwan_hr/models/insurance_plan.py::LiwanHrInsurancePlan._liwan_alert_company': Declared(
        AT_SOURCE, guard='_liwan_alert_recipients'),
    'liwan_hr/models/leave_approver_recipients.py::HrLeave.message_notify': Declared(AT_CALL),
    'liwan_hr/models/leave_notifications.py::HrLeave._liwan_notify_approvers': Declared(
        AT_SOURCE, 'the HR approvers come from _liwan_hr_approvers and the reviewers of a stage from the approval engine, '
                   'which leave support out too',
        guard='_liwan_direct_manager', where='liwan_hr/models/hr_leave.py', count=2),
    'liwan_hr/models/leave_notifications.py::HrLeave._liwan_notify_decision': Declared(
        NOT_SUPPORT, 'tells the account of an employee, and linking one to a support account is refused. The stock employee of '
                     'base.user_admin on a non-SaaS workspace is the known exception (decided to leave)', count=2),
    'liwan_hr/models/hr_warning.py::LiwanHrWarning._liwan_notify_employee': Declared(
        NOT_SUPPORT, 'tells the warned employee, whose account cannot be a support one; same known exception as the leave decision'),
    'liwan_hr/models/shift_request.py::LiwanHrShiftRequest._liwan_notify_managers': Declared(AT_CALL),
    'liwan_hr/models/shift_request.py::LiwanHrShiftRequest._liwan_notify_requester': Declared(AT_CALL),
    'liwan_hr/models/hr_payslip.py::HrPayslip._liwan_queue_payslip_mail': Declared(
        NOT_SUPPORT, 'mails the private address on file of an employee who left'),
    # money and customers
    'liwan_finance/models/notification_types.py::notify_hold': Declared(
        AT_CALL, 'the author of the schedule is added after the holders; support holds no finance permission to write one'),
    'liwan_finance/models/zatca_expiry_alerts.py::LiwanFinanceZatcaExpiryAlerts._liwan_alert_company': Declared(AT_CALL),
    'liwan_finance/models/payment_reminder.py::LiwanFinancePaymentReminder._liwan_send_reminder': Declared(
        NOT_SUPPORT, CUSTOMER_ADDRESS),
    'liwan_payments/models/buy_verification.py::LiwanOSPaymentsBuyVerification._liwan_send_code': Declared(
        AT_SOURCE, 'rechecks the eligible buyer and its linked accounts again before deferred delivery', guard='_liwan_recipient'),
    'liwan_sales/models/customer_answer.py::LiwanSalesAnswer._liwan_notify_salesperson': Declared(AT_CALL),
    'liwan_sales/models/quotation_document.py::LiwanSalesDocument._liwan_mail': Declared(NOT_SUPPORT, CUSTOMER_ADDRESS),
    'liwan_subscriptions/models/subscription_notice.py::LiwanSubscriptionNotices._liwan_notify_team': Declared(
        AT_SOURCE, 'the seller is added to the holders, and reads subscriptions, which support does not', guard='_liwan_team'),
    'liwan_subscriptions/models/subscription_notice.py::LiwanSubscriptionNotices._liwan_mail_team': Declared(
        AT_SOURCE, 'takes the users _liwan_notify_team rang', guard='_liwan_team',
        where='liwan_subscriptions/models/subscription_notice.py'),
    'liwan_subscriptions/models/subscription_notice.py::LiwanSubscriptionNotices._liwan_notify_seller': Declared(
        NOT_SUPPORT, 'the seller must read subscriptions, and support holds no subscriptions permission'),
    'liwan_subscriptions/models/subscription_notice.py::LiwanSubscriptionNotices._liwan_notify_customer': Declared(
        NOT_SUPPORT, CUSTOMER_ADDRESS),
    'liwan_queue/models/queue_day.py::LiwanQueueService._liwan_warn_long_waits': Declared(AT_CALL),
    # inbox and integrations
    'liwan_inbox/models/channel_health.py::LiwanInboxChannelHealth._liwan_bell_managers': Declared(
        AT_SOURCE, guard='_liwan_managers'),
    'liwan_inbox/models/conversation_automation.py::LiwanInboxConversationAutomation._liwan_notify_assigned': Declared(
        NOT_SUPPORT, 'an assignee replies to conversations, a permission the support role does not hold'),
    'liwan_inbox/models/conversation_automation.py::LiwanInboxConversationAutomation._liwan_alert': Declared(
        NOT_SUPPORT, 'the agents reply to conversations, a permission the support role does not hold'),
    'liwan_integrations_notify/models/endpoint_disabled.py::LiwanIntegrationsEndpointDisabled._liwan_notify_endpoint_disabled':
        Declared(AT_CALL),
    # paid invoices
    'liwan_payments_notify/models/invoice_mail.py::AccountMove._liwan_queue_mail': Declared(NOT_SUPPORT, CUSTOMER_ADDRESS),
    'liwan_payments_notify/models/unmailed_notice.py::AccountMove._liwan_tell_unmailed': Declared(AT_CALL),
    # AI, CRM, support desk and calls
    'liwan_ai_notify/models/limit_warning.py::LiwanAiLimitAudit._liwan_deliver_warnings': Declared(AT_CALL),
    'liwan_crm/models/crm_lead_flow.py::CrmLeadFlow._liwan_notify_assigned': Declared(
        AT_SOURCE, 'tells who was just given an opportunity, and nobody else may own one',
        guard='_liwan_may_own', where='liwan_crm/models/distribution.py'),
    'liwan_crm/models/crm_lead_flow.py::CrmLeadFlow._liwan_notify_managers': Declared(AT_CALL),
    'liwan_crm/models/sales_request.py::LiwanOSCrmSalesRequest._liwan_deliver_pending': Declared(
        AT_CALL, 'filters the owner or fallback managers with _liwan_is_vendor_support before delivering to their partners'),
    'liwan_crm/models/followup.py::LiwanCrmFollowup._liwan_ring': Declared(
        AT_SOURCE, 'its one caller leaves out the opportunities support still holds',
        guard='_liwan_ring_due_follow_ups', where='liwan_crm/models/followup.py'),
    'liwan_helpdesk/models/helpdesk_service.py::LiwanHelpdeskService._liwan_notify': Declared(
        AT_SOURCE, 'tells the assignee, whom its callers take from the staff of the desk',
        guard='_liwan_staff', where='liwan_helpdesk/models/helpdesk_service.py'),
    'liwan_helpdesk/models/helpdesk_cron.py::LiwanHelpdeskCron._liwan_close_ticket': Declared(AT_CALL),
    'liwan_helpdesk/models/helpdesk_service.py::LiwanHelpdeskService._liwan_mail_customer': Declared(NOT_SUPPORT, CUSTOMER_ADDRESS),
    'liwan_telephony/models/telephony_report_schedule.py::LiwanOSTelephonyReportSchedule._liwan_queue_due': Declared(
        AT_SOURCE, guard='_liwan_recipient_allowed', where='liwan_telephony/models/telephony_report_service.py'),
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
    """Every outermost function of a module; what is nested in one belongs to it.

    The other statements of a class or a module (a lambda default, a table of callables, a conditional definition) are one
    more entry, `<body>`, so nothing is out of sight.
    """
    def walk(nodes, prefix, model):
        rest = []
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield Function(f'{rel}::{prefix}{node.name}', node.name, model, node)
            elif isinstance(node, ast.ClassDef):
                yield from walk(node.body, f'{prefix}{node.name}.', class_model(node, known))
            else:
                rest.append(node)
        if rest:
            yield Function(f'{rel}::{prefix}<body>', '<body>', model, ast.Module(body=rest, type_ignores=[]))
    return list(walk(tree.body, '', None))


def receiver_model(node, function, known, seen=()):
    """The model a method is asked on, or None when the source does not say it plainly."""
    while isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr in ANSWERS:
            return ANSWERS[node.func.attr]
        if node.func.attr not in SAME_MODEL:
            return None
        node = node.func.value
    if isinstance(node, ast.Subscript):
        base = node.value
        is_env = (isinstance(base, ast.Attribute) and base.attr == 'env') or (isinstance(base, ast.Name) and base.id == 'env')
        return text(node.slice, known) if is_env else None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'super':
        return function.model
    if not isinstance(node, ast.Name) or node.id in seen:
        return None
    if node.id in ('self', 'cls'):
        return function.model
    if any(isinstance(item, ast.arg) and item.arg == node.id for item in ast.walk(function.node)):
        return None
    bound = [item for item in ast.walk(function.node) if isinstance(item, ast.Name) and item.id == node.id
             and isinstance(item.ctx, ast.Store)]
    values = [item.value for item in ast.walk(function.node) if isinstance(item, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == node.id for target in item.targets)]
    models = {receiver_model(value, function, known, (*seen, node.id)) for value in values}
    return models.pop() if len(models) == 1 and len(bound) == len(values) else None


def addon_modules(root):
    """(path inside its addons folder, syntax tree) of every shipped Python file of every addon."""
    for folder in ADDON_ROOTS:
        base = root / folder
        for path in sorted(base.rglob('*.py')):
            rel = path.relative_to(base)
            if not SKIPPED_FOLDERS & set(rel.parts):
                yield rel.as_posix(), ast.parse(path.read_text(encoding='utf-8'))


def writes_a_delivery(node):
    """Whether a node gives a row one of the `DELIVERY_FIELDS`: a dict entry, a keyword or an assigned key. A domain does not."""
    def on(value):
        return not (isinstance(value, ast.Constant) and not value.value)
    if isinstance(node, ast.Dict):
        return any(isinstance(key, ast.Constant) and key.value in DELIVERY_FIELDS and on(value)
                   for key, value in zip(node.keys, node.values))
    if isinstance(node, ast.keyword):
        return node.arg in DELIVERY_FIELDS and on(node.value)
    return (
        isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store)
        and isinstance(node.slice, ast.Constant) and node.slice.value in DELIVERY_FIELDS
    )


def accessed(node, known):
    """``(receiver, method)`` of an attribute read or of a `getattr` with a written name; None for anything else."""
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
        return node.value, node.attr
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'getattr' and len(node.args) > 1:
        return node.args[0], text(node.args[1], known)
    return None


def census(root, declared):
    """``(sites, by_key)``: how many deliveries each key holds, and the functions of the addons under ROOT by key."""
    scanned = []
    by_key = defaultdict(list)
    for rel, tree in addon_modules(root):
        known = constants(tree)
        for function in functions(tree, rel, known):
            scanned.append((function, known))
            by_key[function.key].append(function)
    watched = set(DELIVERIES)
    for key, item in declared.items():
        if item.way == FORWARDS:
            # Direct row callers are already counted by their known model; a
            # create override must not turn every unknown model's create into mail.
            watched.update((function.model, function.name) for function in by_key.get(key, ())
                           if (function.model, function.name) not in DIRECT_ROWS)
    names = {name for _model, name in watched}
    direct = {name for _model, name in DIRECT_ROWS}
    sites = Counter()
    for function, known in scanned:
        for node in ast.walk(function.node):
            sites[function.key] += writes_a_delivery(node)
            receiver, method = accessed(node, known) or (None, None)
            if method in names | direct:
                model = receiver_model(receiver, function, known)
                sites[function.key] += (model, method) in DIRECT_ROWS or (
                    method in names and (model is None or bool({(model, method), (None, method)} & watched))
                )
    return +sites, by_key


def names_support(function):
    """Whether a function still reads the vendor support group."""
    return any(
        (isinstance(node, ast.Attribute) and node.attr in SUPPORT_READERS)
        or (isinstance(node, ast.Constant) and node.value in SUPPORT_READERS)
        for node in ast.walk(function.node)
    )


def called_names(function):
    """Every name a function mentions: what it may call."""
    return {node.attr for node in ast.walk(function.node) if isinstance(node, ast.Attribute)} | {
        node.id for node in ast.walk(function.node) if isinstance(node, ast.Name)
    }


def in_file(file, by_key):
    return [function for key, group in by_key.items() if key.split('::')[0] == file for function in group]


def with_callees(key, by_key):
    """The function of KEY and the functions of its own file that it calls."""
    (function,) = by_key[key]
    names = called_names(function)
    return [function, *(other for other in in_file(key.split('::')[0], by_key) if other.name in names and other is not function)]


def source_problem(key, item, by_key):
    """What is wrong with an `AT_SOURCE` declaration, or None."""
    file = item.where or key.split('::')[0]
    if not any(function.name == item.guard and names_support(function) for function in in_file(file, by_key)):
        return f'its source {item.guard or "(none named)"} does not read the support group in {file}'
    if not item.where and not any(item.guard in called_names(function) for function in with_callees(key, by_key)):
        return f'neither it nor what it calls asks {item.guard}; name the file of the guard in `where`'
    return None


def declaration_problem(key, item, by_key):
    """What is wrong with the declaration of a function that does deliver, or None."""
    if item.way == AT_CALL and not names_support(by_key[key][0]):
        return f'declared "{AT_CALL}" and no longer reads the support group'
    if item.way == AT_SOURCE:
        return source_problem(key, item, by_key)
    if item.way == NOT_SUPPORT and not item.why:
        return f'declared "{item.way}" without a reason'
    return None


def problems(root, declared):
    sites, by_key = census(root, declared)
    result = []
    for key, count in sorted(sites.items()):
        if len(by_key[key]) > 1:
            result.append(f'{key}: defined {len(by_key[key])} times, one declaration cannot speak for them all')
        elif key not in declared:
            result.append(f'{key}: delivers to a person and does not declare how it leaves vendor support out')
        elif declared[key].count != count:
            result.append(f'{key}: {count} deliveries, {declared[key].count} declared')
        else:
            problem = declaration_problem(key, declared[key], by_key)
            result += [f'{key}: {problem}'] if problem else []
    result += [f'{key}: stale declaration, it delivers nothing now' for key in sorted(declared) if key not in sites]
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
            'getattr': "getattr(self.env['liwan.notify.service'], '_liwan_deliver')('m', 1, 'k', partner, 'b')",
            'getattr of a constant': "getattr(self.env['liwan.notify.service'], METHOD)('m', 1, 'k', partner, 'b')",
            'stock notice': "self.env['res.partner'].message_notify(partner_ids=ids, body='b')",
            'stock template': "template.send_mail(1)",
            'stock activity': "self.activity_schedule('x', user_id=user.id)",
            'unknown receiver': "self._bell()._liwan_deliver('m', 1, 'k', partner, 'b')",
            'mail': "self.env['liwan.notify.mail']._liwan_send(user, 's', 'k', ())",
        }
        for name, line in spellings.items():
            for folder in ADDON_ROOTS:
                with self.subTest(spelling=name, folder=folder):
                    source = f"SERVICE = 'liwan.notify.service'\nMETHOD = '_liwan_deliver'\nclass Probe:\n    _inherit = 'probe'\n    def ring(self):\n        {line}\n"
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

    def test_a_direct_row_forwarder_keeps_known_creates_without_watching_unrelated_creates(self):
        source = (
            "class Mail:\n    _inherit = 'mail.mail'\n"
            "    def create(self, values):\n        return super().create(values)\n"
            "def queue(env):\n    env['mail.mail'].create({'email_to': 'customer@example.test'})\n"
            "def unrelated(factory):\n    factory().create({'name': 'not a delivery'})\n"
        )
        declared = {'liwan_probe/models/probe.py::Mail.create': Declared(FORWARDS)}
        found = self.check(source, declared)
        self.assertEqual(len(found), 1, found)
        self.assertIn('::queue: delivers to a person', found[0])

    def test_a_generic_forwarder_still_watches_an_unknown_receiver(self):
        source = (
            "class Probe:\n    _inherit = 'probe'\n"
            "    def tell(self, partner):\n        self.env['liwan.notify.service']._liwan_deliver('m', 1, 'k', partner, 'b')\n"
            "def ring(factory, partner):\n    factory().tell(partner)\n"
        )
        declared = {'liwan_probe/models/probe.py::Probe.tell': Declared(FORWARDS)}
        (problem,) = self.check(source, declared)
        self.assertIn('::ring: delivers to a person', problem)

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

    def test_a_row_written_without_the_senders_is_a_delivery(self):
        spellings = {
            'bell values': "self.env['mail.message'].create({'model': 'm', 'liwan_notification': True})",
            'bell keyword': "self.env['mail.message'].create(dict(model='m', liwan_notification=True))",
            'bell key': "vals = {}\n        vals['liwan_notification'] = True",
            'inbox row': "self.env['mail.notification'].create({'res_partner_id': 1})",
            'mail': "self.env['mail.mail'].sudo().create({'email_to': 'a'})",
            'mail variable': "Mail = self.env['mail.mail']\n        Mail.create({'email_to': 'a'})",
            'text message': "self.env['sms.sms'].create({'number': '1'})",
            'mail kind': "rows.create({'email_to': 'a', 'liwan_kind': 'probe.kind'})",
            'mail outbox': "self.env['liwan.mail.send']._liwan_outbox().create({'email_to': 'a'})",
        }
        for name, line in spellings.items():
            with self.subTest(spelling=name):
                (problem,) = self.check(f'class Probe:\n    def ring(self):\n        {line}\n', {})
                self.assertIn('Probe.ring: delivers to a person', problem)
        quiet = (
            "self.env['mail.message'].search([('liwan_notification', '=', True)])",
            "self.env['mail.mail'].search([('liwan_kind', '=', 'probe.kind')])",
            "self.env['res.partner'].create({'name': 'a'})",
            "getattr(self, 'name')",
        )
        for line in quiet:
            with self.subTest(quiet=line):
                self.assertEqual(self.check(f'class Probe:\n    def read(self):\n        return {line}\n', {}), [])

    def test_two_functions_of_one_name_do_not_hide_each_other(self):
        ring = "class Probe:\n    def ring(self):\n        self.env['liwan.notify.service']._liwan_deliver('m', 1, 'k', p, 'b')\n"
        quiet = 'class Probe:\n    def ring(self):\n        return None\n'
        declared = {'liwan_probe/models/probe.py::Probe.ring': Declared(NOT_SUPPORT, 'why')}
        for source in (quiet + ring, ring + quiet, ring + ring):
            with self.subTest(source=source):
                (problem,) = self.check(source, declared)
                self.assertIn('Probe.ring: defined 2 times', problem)

    def test_code_outside_a_function_is_scanned(self):
        deliver = "env['liwan.notify.service']._liwan_deliver('m', 1, 'k', p, 'b')"
        sources = (
            ('::Probe.<body>', f'class Probe:\n    send = fields.Char(default=lambda self: self.{deliver})\n'),
            ('::<body>', f'SENDERS = {{"bell": lambda env, p: {deliver}}}\n'),
            ('::<body>', f'if True:\n    def ring(env, p):\n        {deliver}\n'),
        )
        for key, source in sources:
            with self.subTest(source=source):
                (problem,) = self.check(source, {})
                self.assertIn(f'probe.py{key}: delivers to a person', problem)

    def test_a_source_guard_is_asked_or_its_file_is_named(self):
        key = 'liwan_probe/models/probe.py::Probe.ring'
        here = 'liwan_probe/models/probe.py'
        guard = "    def _team(self):\n        return service._liwan_users_with_capability(company, 'k')\n"
        send = "self.env['liwan.notify.service']._liwan_deliver('m', 1, 'k', users, 'b')\n"
        asks = f'class Probe:\n{guard}    def ring(self):\n        users = self._team()\n        {send}'
        through = (
            f'class Probe:\n{guard}    def _pick(self):\n        return self._team()\n'
            f'    def ring(self):\n        users = self._pick()\n        {send}'
        )
        handed = f'class Probe:\n{guard}    def ring(self, users):\n        {send}'
        gone = handed.replace('_liwan_users_with_capability', '_liwan_everyone')
        cases = (
            (asks, '', None), (through, '', None), (handed, here, None),
            (handed, '', 'neither it nor what it calls asks _team'),
            (gone, here, f'does not read the support group in {here}'),
            (handed, 'liwan_probe/models/other.py', 'does not read the support group in liwan_probe/models/other.py'),
        )
        for source, where, expected in cases:
            with self.subTest(expected=expected, where=where, source=source):
                found = self.check(source, {key: Declared(AT_SOURCE, guard='_team', where=where)})
                self.assertEqual(len(found), 1 if expected else 0, found)
                if expected:
                    self.assertIn(expected, found[0])


if __name__ == '__main__':
    unittest.main()
