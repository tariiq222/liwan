# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The bell rows a tenant's AI settings managers get: once a month per message limit when usage reaches 80% of it, and per
granted balance total when the prepaid balance falls below 20% of it and again when it can no longer pay a run.

One lookup is elevated: the users who may be managers, because a record rule hides the users of the root company from a branch
sender who reads users. Everything after it runs unelevated: who still manages the tenant's settings is judged, and a limit
warning is delivered, in the environment of the message that crossed the threshold. The balance warnings are delivered by a cron
as the superuser, because the recorder that deducts the charges holds one capability and cannot deliver to the managers. A row
shows only to a user who still holds ``ai.settings.manage`` in the tenant's root company, from whichever company they work in.
"""
from odoo import api, fields, models
from odoo.tools import html2plaintext

from odoo.addons.liwan_ai.models.access_service import AI_SETTINGS_MANAGE
from odoo.addons.liwan_ai.models.ai_audit import HELP_TRAIL_CONTEXT, HELP_TRAIL_TOKEN
from odoo.addons.liwan_ai.models.ai_balance import RUN_RESERVE
from odoo.addons.liwan_ai.models.tool_registry import ASSIST_KINDS
from odoo.addons.liwan_api.models.ai_agent_registry import AI_SERVICE_FEATURE
from odoo.addons.liwan_api.serializers.common import iso

KIND = 'ai.limit_warning'
SETTINGS_MODEL = 'liwan.ai.settings'
WARNING_RATIO = 0.8
# The balance warns once below this share of the cumulative granted total, and once at zero; a new top-up changes the total.
BALANCE_LOW_RATIO = 0.2
BODIES = {
    'messages': 'وصل استخدام رسائل الذكاء الاصطناعي هذا الشهر إلى 80% من الحد.',
    'assist': 'وصل استخدام مساعدَي الإعداد والمساعدة هذا الشهر إلى 80% من الحد.',
    'balance_low': 'انخفض رصيد الذكاء الاصطناعي إلى أقل من 20% من إجمالي ما اشتُري منه.',
    'balance_empty': 'نفد رصيد الذكاء الاصطناعي. يتوقف المساعد عن بدء محادثات جديدة حتى يُشحن الرصيد.',
}


class LiwanAiLimitMessage(models.Model):
    _inherit = 'mail.message'

    liwan_notification_kind = fields.Selection(
        selection_add=[(KIND, 'AI limit warning')], ondelete={KIND: 'cascade'},
    )


class LiwanAiLimitTypes(models.AbstractModel):
    _inherit = 'liwan.notify.registry'

    @api.model
    def _liwan_notification_types(self):
        return (
            *super()._liwan_notification_types(),
            {'kind': KIND, 'owner': 'liwan_ai_notify', 'model': SETTINGS_MODEL, 'feature_key': AI_SERVICE_FEATURE},
        )

    @api.model
    def _liwan_notify_visible_domain(self):
        domains = super()._liwan_notify_visible_domain()
        if self.env['liwan.ai.audit']._liwan_manages_tenant_ai(self.env.user):
            domains.append([
                ('mail_message_id.liwan_notification_kind', '=', KIND),
                ('mail_message_id.model', '=', SETTINGS_MODEL),
            ])
        return domains

    @api.model
    def _liwan_notify_dump(self, row, extra):
        message = row.mail_message_id
        if message.liwan_notification_kind == KIND:
            return {
                'id': row.id,
                'kind': KIND,
                'title': html2plaintext(message.body).strip(),
                'created_at': iso(message.date),
                'is_read': bool(row.is_read),
            }
        return super()._liwan_notify_dump(row, extra)


class LiwanAiLimitAudit(models.Model):
    _inherit = 'liwan.ai.audit'

    @api.model_create_multi
    def create(self, vals_list):
        rows = super().create(vals_list)
        if any(row.kind == 'message' for row in rows):
            self._liwan_warn_near_limits(('messages',))
        if any(row.kind in ASSIST_KINDS for row in rows):
            # Parent create has already admitted these help rows through the read-only fence. Lend its
            # unforgeable pass only to this derived bell delivery; neither self nor returned rows keep it.
            warning = self.with_context(**{HELP_TRAIL_CONTEXT: HELP_TRAIL_TOKEN}) if self._liwan_ai_read_only() else self
            warning._liwan_warn_near_limits(('assist',))
        return rows

    @api.model
    def _liwan_manages_tenant_ai(self, user):
        """True for a user who holds ``ai.settings.manage`` in the tenant's root company, whatever company the session is in.

        The keys are read directly: ``_liwan_has_capability`` answers only for the session's company and those below it, so
        from a branch it refuses the root.
        """
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        return AI_SETTINGS_MANAGE in self.env['liwan.access.service']._liwan_capability_keys(user, company=root)

    @api.model
    def _liwan_warn_near_limits(self, names):
        """Warn for each of ``names`` (``messages``, ``assist`` for the free agents' budget) whose monthly use reached 80% of its limit."""
        entitlement = self.env['liwan.entitlement.service']
        checks = {
            'messages': (self._liwan_ai_count_messages, 'ai.messages.monthly'),
            'assist': (lambda: self._liwan_ai_count_messages(kinds=ASSIST_KINDS), 'ai.assist.monthly'),
        }
        reached = []
        for name in names:
            count, key = checks[name]
            limit = entitlement._liwan_limit_value(key)
            if limit and count() >= WARNING_RATIO * limit:
                reached.append(name)
        if reached:
            self._liwan_deliver_warnings(reached)

    @api.model
    def _liwan_deliver_warnings(self, reached, period=None):
        """One bell row per manager of the tenant (never vendor support) for each of ``reached``, once per ``period``
        (default: this month) and manager.

        The candidates are found elevated, since `rule_access_users_company` shows a sender who holds ``access.users.read`` only
        the users homed in the working company. Their capability is judged in the caller's environment, and only their contacts
        go on to the delivery.
        """
        access = self.env['liwan.access.service']
        managers = self.env.ref('liwan_ai.group_cap_ai_settings_manage').sudo().user_ids.filtered(
            lambda user: user.active and not access._liwan_is_vendor_support(user)
            and self._liwan_manages_tenant_ai(user),
        )
        period = period or self._liwan_ai_month_label()
        settings = self.env[SETTINGS_MODEL]._liwan_current()
        notify = self.env['liwan.notify.service']
        for name in reached:
            for user in managers:
                notify._liwan_deliver(
                    SETTINGS_MODEL, settings.id, KIND, user.partner_id.with_env(self.env), BODIES[name],
                    key=f'{KIND}:{name}:{period}:{user.id}',
                )


class LiwanAiLimitUsage(models.Model):
    _inherit = 'liwan.ai.usage'

    @api.model
    def _liwan_cron_warn_balance(self):
        """Warn once when the balance falls below 20% of the granted total, and once when it can no longer pay a run.

        A cron runs it, because the usage recorder that deducts the charges cannot deliver to the managers it would tell (it holds
        one capability and nothing else) and the delivery may not be elevated. Each warning is keyed by the granted total it was judged
        against, so a top-up (a larger total) arms both again; running it again changes nothing until the balance crosses a
        threshold. A tenant without a balance never warns. "Empty" is judged against ``RUN_RESERVE``, the amount every new paid run
        must find (``liwan.ai.balance._liwan_ai_blocked``), and only once the free allowance cannot cover it either: a balance
        below the reserve does not stop the assistant while the allowance still pays, and a warning sent then would also use up
        the once-per-total key before the assistant actually stops.
        """
        state = self.env['liwan.ai.balance']._liwan_ai_balance_state()
        granted, left = state['balance_granted'], state['balance_left']
        if not granted:
            return
        if left + (state['allowance_left'] or 0) < RUN_RESERVE:
            self.env['liwan.ai.audit']._liwan_deliver_warnings(['balance_empty'], period=granted)
        elif left < BALANCE_LOW_RATIO * granted:
            self.env['liwan.ai.audit']._liwan_deliver_warnings(['balance_low'], period=granted)
