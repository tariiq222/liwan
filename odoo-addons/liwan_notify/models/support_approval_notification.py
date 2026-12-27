# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The bell rows the tenant's administrators get about the vendor support account.

It changed an approval setting, which it may only while the customer allows it, it archived an employee whose account
stays open until an administrator acts, or an upgrade took it off work that nobody in the company can take over. The platform's own kinds, so they have no feature key. The recipients administer
access in the tenant's root company, whichever company support works in, and the rows stay listed while they do.
"""
from odoo import api, fields, models
from odoo.tools import SQL, html2plaintext

from odoo.addons.liwan_api.serializers.common import iso

APPROVALS_KIND = 'support.approval_settings_changed'
ACCOUNT_KIND = 'employee.archived_access_kept'
UNOWNED_KIND = 'support.work_unowned'
COMPANY_MODEL = 'res.company'
ADMINISTRATION = 'access.users.assign_roles'
BODIES = {
    APPROVALS_KIND: 'غيّر حساب دعم المورّد إعدادًا يخص الاعتماد أو الصلاحيات في منشأتك. التفاصيل في سجل الوصول.',
    ACCOUNT_KIND: 'أرشف حساب دعم المورّد موظفًا وبقي حسابه مفتوحًا. راجع سجل الوصول وعطّل الحساب إن لم يعد له حاجة.',
    UNOWNED_KIND: 'سُحب حساب دعم المورّد من أعمال في منشأتك ولا يوجد من يتولاها. امنح أحد الموظفين صلاحية إسنادها.',
}


class LiwanNotifySupportMessage(models.Model):
    _inherit = 'mail.message'

    liwan_notification_kind = fields.Selection(
        selection_add=[
            (APPROVALS_KIND, 'Support changed an approval setting'),
            (ACCOUNT_KIND, 'Support archived an employee whose account stays open'),
            (UNOWNED_KIND, 'Support left work nobody can take over'),
        ],
        ondelete=dict.fromkeys(BODIES, 'cascade'),
    )


class LiwanNotifySupportTypes(models.AbstractModel):
    _inherit = 'liwan.notify.registry'

    @api.model
    def _liwan_notification_types(self):
        return (
            *super()._liwan_notification_types(),
            *({'kind': kind, 'owner': 'liwan_notify', 'model': COMPANY_MODEL} for kind in BODIES),
        )

    @api.model
    def _liwan_notify_visible_domain(self):
        domains = super()._liwan_notify_visible_domain()
        if self.env['liwan.access.service']._liwan_administers_root(self.env.user):
            domains.append([
                ('mail_message_id.liwan_notification_kind', 'in', list(BODIES)),
                ('mail_message_id.model', '=', COMPANY_MODEL),
            ])
        return domains

    @api.model
    def _liwan_notify_dump(self, row, extra):
        message = row.mail_message_id
        if message.liwan_notification_kind in BODIES:
            return {
                'id': row.id,
                'kind': message.liwan_notification_kind,
                'title': html2plaintext(message.body).strip(),
                'created_at': iso(message.date),
                'is_read': bool(row.is_read),
            }
        return super()._liwan_notify_dump(row, extra)


class LiwanNotifySupportService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_support_changed_approvals(self, record):
        super()._liwan_support_changed_approvals(record)
        self._liwan_tell_root_administrators(APPROVALS_KIND)

    @api.model
    def _liwan_support_kept_account(self, user):
        super()._liwan_support_kept_account(user)
        self._liwan_tell_root_administrators(ACCOUNT_KIND)

    @api.model
    def _liwan_tell_root_administrators(self, kind, body=None):
        """One row of KIND per administrator and request: a form that changes several settings rings once. BODY replaces the
        text of the kind."""
        notify = self.env['liwan.notify.service']
        root = self._liwan_policy_company()
        for user in self._liwan_root_administrators():
            key = f'{kind}:{self.env.cr.now().isoformat()}:{user.id}'
            # Only the recipient reads their own bell rows; the lookup of the acting account would find nothing.
            if not notify.with_env(user.env)._liwan_key_taken(key):
                notify._liwan_deliver(COMPANY_MODEL, root.id, kind, user.partner_id, body or BODIES[kind], key=key)

    @api.model
    def _liwan_administers_root(self, user):
        """Whether USER administers access in the tenant's root company; vendor support never does."""
        return ADMINISTRATION in self._liwan_capability_keys(user, company=self._liwan_policy_company())

    @api.model
    def _liwan_root_administrators(self):
        """The active people who administer access in the tenant's root company, each read as themselves.

        The caller sees only the users homed in the company it works in (``rule_access_users_company``), so the holders
        come from the role assignments of the root, and an account is asked in its own environment what the caller may
        not read.
        """
        self.env['liwan.access.assignment'].flush_model(['user_id', 'company_id', 'role_id'])
        self.env['liwan.access.role'].flush_model(['permission_ids'])
        self.env.cr.execute(SQL('''
            SELECT DISTINCT assignment.user_id
              FROM liwan_access_assignment assignment
              JOIN liwan_access_role_permission_rel rel ON rel.role_id = assignment.role_id
              JOIN liwan_access_permission permission ON permission.id = rel.permission_id
             WHERE assignment.company_id = %s AND permission.key = %s
             ORDER BY assignment.user_id
        ''', self._liwan_policy_company().id, ADMINISTRATION))
        # Without the caller's companies, Odoo takes each account's own.
        Users = self.env['res.users'].with_context(allowed_company_ids=[])
        holders = [Users.with_user(user_id).browse(user_id) for user_id, in self.env.cr.fetchall()]
        return [user for user in holders if user.active and not user.share and not self._liwan_is_vendor_support(user)]
