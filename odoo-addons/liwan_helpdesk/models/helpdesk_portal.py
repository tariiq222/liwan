# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The customer's page: a ticket read and answered under its own access token, never a session.

A ticket gets a token when the desk creates it. The token is the only authorization, compared in constant
time; the routes read the row elevated because the public user holds no ACL on a ticket, and the tenant's
company tree bounds what may be read. A wrong token, a ticket of another tenant, a closed page and a missing
ticket all answer the same 404, so the page never tells one from the other.
"""
import secrets
from contextlib import suppress

from odoo import api, fields, models
from odoo.exceptions import MissingError
from odoo.tools import consteq

from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

MAX_TOKEN_LENGTH = 64
TOKEN_FIELD = 'liwan_portal_token'
ONE_TICKET = 1
INVALID = 'invalid'
MISSING = 'Record does not exist'
PAGE_FEATURES = ('helpdesk.enabled', 'helpdesk.portal')
MAX_BODY = 5000


class LiwanHelpdeskPortal(models.AbstractModel):
    _name = 'liwan.helpdesk.portal'
    _description = 'LiwanOS Support Desk customer page'
    _liwan_scope = 'global'

    @api.model
    def _liwan_issue_token(self, ticket):
        """Give the ticket its customer token (created once, stable afterwards)."""
        if not ticket[TOKEN_FIELD]:
            ticket.write({TOKEN_FIELD: secrets.token_urlsafe(32)})
        return ticket[TOKEN_FIELD]

    @api.model
    def _liwan_ticket(self, ticket_id, token):
        """The ticket of ``ticket_id`` when ``token`` is its own and it is in this tenant, else :class:`MissingError`."""
        supplied = token if isinstance(token, str) and len(token) <= MAX_TOKEN_LENGTH else ''
        # The public user holds no ACL on a ticket: the token is the only authorization, and it can be compared
        # only after the row is read.
        ticket = self.env['helpdesk.ticket'].sudo().search([('id', '=', ticket_id)])
        expected = ticket[TOKEN_FIELD] or ''
        matches = consteq(expected.encode(), supplied.encode())
        if not (ticket and supplied and matches) or not self._liwan_in_tenant(ticket.company_id):
            raise MissingError(self.env._(MISSING))
        return ticket.with_company(ticket.company_id).with_context(active_test=True)

    @api.model
    def _liwan_in_tenant(self, company):
        """Whether ``company`` is the tenant's root company or one of its branches."""
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        return bool(root) and (company == root or company.parent_path.startswith(root.parent_path))

    @api.model
    def _liwan_open_by_id(self, ticket_id, token):
        """The page of one ticket, for its own token."""
        ticket = self._liwan_ticket(ticket_id, token)
        self._liwan_require_enabled(ticket)
        return self._liwan_dump(ticket)

    @api.model
    def _liwan_link(self, ticket):
        """The customer's absolute link, for an agent who may write the ticket.

        A ticket created before the token column existed gets one here; the route that reads the page never writes.
        """
        self._liwan_require_enabled(ticket)
        return self._liwan_url(ticket)

    @api.model
    def _liwan_url(self, ticket):
        """The customer's absolute link of ``ticket``, with no check that the page is on.

        The link resolves only while the tenant carries the page and keeps it switched on; a new ticket already holds
        its token, so the intake route builds the link it answers with through this, and an agent's copy goes through
        ``_liwan_link``.
        """
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '').rstrip('/')
        token = ticket[TOKEN_FIELD] or self._liwan_issue_token(ticket)
        return '%s/support/%s?token=%s' % (base, ticket.id, token)

    @api.model
    def _liwan_require_enabled(self, ticket):
        """The page exists while the tenant carries the application and its page and the company keeps it on.

        The entitlement keys are read with the platform's own reader (not the raw payload), so an unset key counts
        as absent; the company switch is the tenant's own policy, read elevated because the public user holds no ACL
        on the settings table and only that boolean leaves. Either refusal is the same 404 as a wrong token.
        """
        service = self.env['liwan.entitlement.service'].with_company(ticket.company_id)
        for key in PAGE_FEATURES:
            try:
                service.require_read(key)
            except LiwanAccessRule as error:
                raise MissingError(self.env._(MISSING)) from error
        settings = self.env['liwan.helpdesk.settings'].sudo().search(
            [('company_id', '=', ticket.company_id.id)], limit=ONE_TICKET,
        )
        if settings and not settings.portal_enabled:
            raise MissingError(self.env._(MISSING))

    def _liwan_dump(self, ticket):
        """The page as the customer reads it: the request, the public thread and the actions its state allows."""
        messages = self.env['mail.message'].sudo()._liwan_ticket_thread(ticket, public_only=True)
        company = ticket.company_id
        return {
            'number': ticket.number,
            'subject': ticket.name,
            'description': ticket.description or '',
            'stage': {'name': ticket.stage_id.name, 'closed': bool(ticket.stage_id.closed)},
            'priority': ticket.priority,
            'created_at': iso(ticket.create_date),
            'closed_at': iso(ticket.closed_date),
            'company': {
                'name': company.name,
                'logo': bool(company.logo),
                'phone': company.phone or None,
                'email': company.email or None,
            },
            'messages': [
                {
                    'id': message.id,
                    'body': message.body or '',
                    'author': message.author_id.display_name or '',
                    'created_at': iso(message.date),
                    'from_customer': bool(ticket.partner_id and message.author_id == ticket.partner_id),
                }
                for message in messages
            ],
            'actions': {
                'reply': not ticket.stage_id.closed,
                'close': not ticket.stage_id.closed,
            },
        }

    @api.model
    def _liwan_reply(self, ticket_id, token, body):
        """The customer's answer: a public comment on the ticket, which reopens it when it was waiting on them."""
        ticket = self._liwan_ticket(ticket_id, token)
        self._liwan_require_enabled(ticket)
        text = body.strip() if isinstance(body, str) else ''
        if not text or len(text) > MAX_BODY:
            raise LiwanAccessRule(
                INVALID, self.env._('body is required and at most %(max)s characters', max=MAX_BODY),
                field='body', status=422,
            )
        if ticket.stage_id.closed:
            raise LiwanAccessRule(INVALID, self.env._('the ticket is closed'), field='body', status=422)
        ticket.message_post(
            body=text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('\n', '<br>'),
            message_type='comment', subtype_xmlid='mail.mt_comment',
            author_id=ticket.partner_id.id or ticket.create_uid.partner_id.id,
        )
        changes = {'liwan_last_activity_at': fields.Datetime.now()}
        if ticket.stage_id.unattended:
            # A company with no open stage keeps the ticket where it waits: the answer is still recorded.
            with suppress(LiwanAccessRule):
                changes['stage_id'] = self._liwan_stage(ticket).id
        ticket.write(changes)
        return self._liwan_dump(ticket)

    @api.model
    def _liwan_close(self, ticket_id, token):
        """The customer closes the ticket."""
        ticket = self._liwan_ticket(ticket_id, token)
        self._liwan_require_enabled(ticket)
        if ticket.stage_id.closed:
            raise LiwanAccessRule(INVALID, self.env._('the ticket is already closed'), status=422)
        closed = self._liwan_stage(ticket, closed=True)
        ticket.write({'stage_id': closed.id})
        return self._liwan_dump(ticket)

    def _liwan_stage(self, ticket, *, closed=False):
        """The stage ``ticket`` moves to, read in the ticket's own elevated environment.

        ``_liwan_ticket`` already read the ticket in its own company, and the token is the whole authorization, so the
        stage is read through that same environment: the public user holds no ACL on a stage. The engine's inline lookup
        had no fallback for a teamless ticket - an empty team offers only the stages no team holds - so this one takes the
        stage of the company that owns the ticket, exactly as the agents' action path decides it.
        """
        service = ticket.env['liwan.helpdesk.service']
        return service._liwan_default_stage(ticket.team_id, ticket.company_id, closed=closed)
