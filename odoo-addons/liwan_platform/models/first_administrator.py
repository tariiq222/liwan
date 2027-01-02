# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from urllib.parse import urlsplit

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import email_normalize

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

NAME_VARIABLE = 'FIRST_ADMIN_NAME'
EMAIL_VARIABLE = 'FIRST_ADMIN_EMAIL'
ADMINISTRATION = 'access.users.assign_roles'
# The email thread dies with the shell that started it: a delivery still pending this long after the invitation was
# issued (well above the script's wait) never happened.
UNDELIVERED_AFTER = timedelta(minutes=10)
# What inviting an address that already belongs to an account answers; ``not_found`` when it is homed elsewhere.
TAKEN_LOGIN_CODES = frozenset({'account_exists', 'not_found'})
# Stock seeds ``web.base.url`` with a loopback address, which no invitation may carry.
LOOPBACK_HOSTS = frozenset({'localhost', '127.0.0.1', '::1'})


class LiwanFirstAdministrator(models.AbstractModel):
    """The customer's first administrator of a non-SaaS workspace, invited by the operator (``deploy/seed_first_admin.py``).

    After such an install the only account is vendor support, which adds no person (``account_fence``). The system
    identity therefore sends the ordinary invitation. A SaaS workspace gets its administrator from provisioning.
    """
    _name = 'liwan.first.administrator'
    _description = 'LiwanOS First Customer Administrator'
    _liwan_scope = 'global'

    @api.model
    def _liwan_invite(self, values):
        """Invite the person VALUES names (the operator's environment): ``(the invited user or none, what happened)``.

        It invites nobody, and reads no variable, in a workspace that is not non-SaaS, once a customer account that
        accepted holds system administration, or while an invitation to hold it can still be used. An invitation that
        expired, whose email failed or was never delivered is cancelled first. Anything missing raises before a
        record changes.
        """
        if not self.env.user._is_superuser():
            msg = 'only the system identity invites the first administrator'
            raise AccessError(msg)
        nobody = self.env['res.users']
        profile = self.env['liwan.entitlement.service']._liwan_profile()
        if profile.commercial_mode != 'non_saas':
            return nobody, 'not a non-SaaS workspace; nothing to do'
        service = self._liwan_service()
        company = service.env.company
        holders = service._liwan_users_with_capability(company, ADMINISTRATION)
        invitations = service._liwan_invitation_states(holders)
        if not all(invitations.values()):
            return nobody, 'a customer account already administers this workspace; nobody was invited'
        stalled = service._liwan_iso(fields.Datetime.now() - UNDELIVERED_AFTER)
        for invitation in invitations.values():
            undelivered = invitation['delivery'] == 'failed' or (
                invitation['delivery'] == 'pending' and invitation['issued_at'] <= stalled
            )
            if invitation['state'] == 'pending' and not undelivered:
                return nobody, f'an invitation is pending until {invitation["expires_at"]}; nobody was invited'
        name, login = self._liwan_invitee(values)
        self._liwan_require_outbound_mail()
        # An employee too, as in a SaaS workspace: only that role has a personal task list.
        roles = self.env.ref('liwan_core.role_system_admin') | self.env.ref('liwan_core.role_employee')
        try:
            # A refused address leaves the invitations it was to replace as they were.
            with self.env.cr.savepoint():
                for holder in holders:
                    self._liwan_withdraw(holder)
                user = service._liwan_invite_account(name, login, [
                    {'role_id': role.id, 'company_id': company.id} for role in roles
                ])
        except LiwanAccessRule as error:
            if error.code not in TAKEN_LOGIN_CODES:
                raise
            msg = f'{EMAIL_VARIABLE} already belongs to an account'
            raise UserError(msg) from None
        return user, 'invitation sent'

    @api.model
    def _liwan_delivery(self, user):
        """``pending``, ``sent`` or ``failed``: what became of the email of USER's invitation."""
        invitation = self._liwan_service()._liwan_invitation_states(user)[user.id]
        # No pending invitation is left once the invitee has accepted, so the email arrived.
        return invitation['delivery'] if invitation else 'sent'

    @api.model
    def _liwan_withdraw(self, user):
        """Cancel the invitation of USER, which can no longer be used."""
        service = self._liwan_service()
        service._liwan_cancel_invitation(user.with_env(service.env), service._liwan_user_version(user))

    @api.model
    def _liwan_service(self):
        """The account service, working in the root company of the workspace."""
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        return self.env['liwan.access.service'].with_company(root)

    @api.model
    def _liwan_invitee(self, values):
        """The name and the login of the invitee. An error names the variable and never repeats its value."""
        name, address = ((values.get(variable) or '').strip() for variable in (NAME_VARIABLE, EMAIL_VARIABLE))
        missing = [variable for variable, value in ((NAME_VARIABLE, name), (EMAIL_VARIABLE, address)) if not value]
        if missing:
            msg = f'set {" and ".join(missing)}'
            raise UserError(msg)
        login = email_normalize(address)
        if not login:
            msg = f'{EMAIL_VARIABLE} must be one email address'
            raise UserError(msg)
        for support in self._liwan_service()._liwan_vendor_support_users():
            if login in (email_normalize(support.email), email_normalize(support.login)):
                msg = f"{EMAIL_VARIABLE} is a vendor support address; name the customer's own administrator"
                raise UserError(msg)
        return name, login

    @api.model
    def _liwan_require_outbound_mail(self):
        """Refuse, naming what is missing, while an invitation could not reach its reader."""
        outbound = self.env['liwan.outbound.mail']
        sender = outbound._liwan_sender()
        host = urlsplit(outbound._liwan_base_url()).hostname
        missing = []
        if not sender:
            missing.append('a sender address (mail.default.from, or email_from in the Odoo configuration)')
        if not host or host in LOOPBACK_HOSTS:
            missing.append('the public address of the workspace (web.base.url)')
        if missing:
            msg = f'outgoing mail is not configured: set {" and ".join(missing)}'
            raise UserError(msg)
        try:
            # None while a test runs: stock then opens no connection.
            session = self.env['ir.mail_server']._connect__(smtp_from=sender)
            if session:
                session.quit()
        except (OSError, UserError) as error:
            msg = (
                'outgoing mail is not configured: no outgoing mail server accepted the connection '
                f'(ir.mail_server, or smtp_server in the Odoo configuration): {type(error).__name__}'
            )
            raise UserError(msg) from None
