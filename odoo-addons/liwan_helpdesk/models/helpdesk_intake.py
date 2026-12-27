# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Support Desk intake: the doorway a product's integration key opens tickets through.

A tenant keeps one or more intakes (name, default team, category, priority). An integration key holding the scope
``helpdesk.tickets.create`` is bound to one intake and names the customer whose tickets they are; a request through
the key becomes a ticket of that customer, routed by the request type's team, then the intake's, then the settings'
default. The key's own machine identity creates the ticket, so every read and write below runs on its ACL rows alone.
Archiving an intake closes the doorway: the key's bound-record check then answers the single refusal.
"""
import secrets

from odoo import fields, models
from odoo.tools import plaintext2html

from .helpdesk_service import invalid
from .helpdesk_settings import PRIORITIES

NAME_MAX = 120


class LiwanHelpdeskIntake(models.Model):
    _name = 'liwan.helpdesk.intake'
    _description = 'Support Desk intake'
    _liwan_scope = 'company'
    _order = 'name, id'
    # Its tickets go to the team: under the team visibility it decides who reads them.
    _liwan_approval_fields = frozenset({'team_id'})
    _liwan_approval_open = {'active': 'A disabled intake takes no ticket, so it routes none.'}

    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True, ondelete='cascade',
    )
    name = fields.Char(required=True)
    # Archived means disabled: a key bound to an archived intake is refused like an unknown key.
    active = fields.Boolean(default=True)
    team_id = fields.Many2one('helpdesk.ticket.team', ondelete='restrict')
    category_id = fields.Many2one('helpdesk.ticket.category', ondelete='restrict')
    priority = fields.Selection(PRIORITIES)

    _name_length = models.Constraint(
        f'CHECK(char_length(name) BETWEEN 1 AND {NAME_MAX})', f'the intake name is 1 to {NAME_MAX} characters',
    )

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """Only an intake that already has a team is fenced: naming its first one stays part of the setup."""
        held = self.browse() if vals is None and not deleted else self.filtered('team_id')
        super(LiwanHelpdeskIntake, held)._liwan_fence_approvals(vals, deleted=deleted)

    def _liwan_route_team(self, request_type):
        """The first team of the request type, the intake and the settings default that is usable in the company."""
        self.ensure_one()
        company = self.company_id
        default = self.env['liwan.helpdesk.settings']._liwan_for(company).default_team_id
        for team in (request_type.team_id, self.team_id, default):
            if team and team.active and team.company_id == company:
                return team
        raise invalid(self.env._('a ticket needs a team'), field='team_id')

    def _liwan_open_ticket(self, customer, request_type, values):
        """The ticket of ``customer`` that a validated request ``values`` opens through this intake.

        ``request_type`` is the company's row of the request's type, read once by the caller (it also words the
        answer). ``values`` is what ``serializers/intake.py`` parsed: ``type``, ``subject``, ``body``, ``page``, the
        optional ``application`` and the sender's ``name``, ``email`` and ``login``. All of it is stored as data; the
        description is the escaped body, never markup from the caller.
        """
        self.ensure_one()
        company = self.company_id
        settings = self.env['liwan.helpdesk.settings']._liwan_for(company)
        team = self._liwan_route_team(request_type)
        ticket = self.env['helpdesk.ticket'].create({
            'name': values['subject'],
            'description': plaintext2html(values['body']),
            'company_id': company.id,
            'team_id': team.id,
            'stage_id': self.env['liwan.helpdesk.service']._liwan_default_stage(team, company).id,
            'priority': self.priority or settings.default_priority,
            'category_id': self.category_id.id,
            'partner_id': customer.id,
            'user_id': False,
            'liwan_portal_token': secrets.token_urlsafe(32),
            'liwan_request_type': values['type'],
            'liwan_requester_name': values['name'],
            'liwan_requester_email': values['email'],
            'liwan_requester_login': values['login'],
            'liwan_request_page': values['page'],
            'liwan_request_application': values.get('application'),
        })
        self.env['liwan.helpdesk.service']._liwan_mail_ack(ticket)
        return ticket
