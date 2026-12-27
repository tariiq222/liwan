# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Support Desk operations behind every route.

One service decides who may create, change, assign, close, reopen and answer a ticket, so the API and
the tests share the same rules. Every operation checks its capability in the company that owns the
ticket, the record visibility and the tenant settings before it writes; a refusal is a
``LiwanAccessRule`` with the HTTP status the client reads (403 forbidden, 404 not found, 409 conflict,
422 invalid).

Nothing here duplicates the OCA engine: the ticket, its stages, the team's working calendar, the SLA
deadlines and the mail thread stay the engine's. The service adds the application's own facts (the
internal requester, the first response, related tickets) and the transitions that need a policy.
"""
import logging
import secrets
from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import MissingError, ValidationError
from odoo.fields import Domain
from odoo.tools import email_normalize, html2plaintext, html_sanitize, plaintext2html

from .access_service import (
    ASSIGN,
    CLOSE,
    MERGE,
    READ,
    REQUESTS_CREATE,
    REQUESTS_READ,
    WRITE,
)
from .helpdesk_request_type import ARABIC, ENGLISH
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_send import deliverable_email

_logger = logging.getLogger(__name__)
MAX_SUBJECT = 200
MAX_DESCRIPTION = 20000
MAX_COMMENT = 5000
PRIORITIES = ('0', '1', '2', '3')
ASSIGNED_KIND = 'helpdesk.assigned'
REPLY_MAIL_KIND = 'helpdesk.reply'
ACK_MAIL_KIND = 'helpdesk.ack'
STAGE_MAIL_KIND = 'helpdesk.stage_changed'
CLOSED_MAIL_KIND = 'helpdesk.closed'
NOT_FOUND = 'not_found'
FORBIDDEN = 'forbidden'
INVALID = 'invalid'
CONFLICT = 'conflict'


def forbidden(message='forbidden'):
    return LiwanAccessRule(FORBIDDEN, message, status=403)


def invalid(message, field=None, details=None):
    return LiwanAccessRule(INVALID, message, field=field, status=422, details=details)


def not_eligible(message, field):
    """The 422 for a person who cannot work the desk (assignee or team member); `reason` is the locale key the UI shows."""
    return invalid(message, field=field, details={'reason': 'helpdesk_person_not_eligible'})


class LiwanHelpdeskService(models.AbstractModel):
    _name = 'liwan.helpdesk.service'
    _description = 'LiwanOS Support Desk operations'
    _liwan_scope = 'global'

    # ------------------------------------------------------------------ helpers

    @api.model
    def _liwan_settings(self, company=None):
        return self.env['liwan.helpdesk.settings']._liwan_for(company or self.env.company)

    @api.model
    def _liwan_keys(self, company=None):
        return self.env['liwan.access.service']._liwan_capability_keys(
            self.env.user, company=company or self.env.company,
        )

    @api.model
    def _liwan_require(self, *capabilities, match='any', company=None):
        keys = self._liwan_keys(company)
        allowed = any(key in keys for key in capabilities) if match == 'any' else all(
            key in keys for key in capabilities)
        if not allowed:
            raise forbidden()

    @api.model
    def _liwan_visible(self, ticket_id, *capabilities):
        """The ticket, when the caller may read it and holds ``capabilities`` in the ticket's own company.

        The record comes first: a hidden or missing ticket is the same 404 whatever the caller holds
        elsewhere, and the capability is then checked in the company that owns the ticket, never in the
        company the browser has active. The desk role is per company, so holding it in a parent company
        says nothing about a ticket of one of its branches.
        """
        ticket = self._liwan_visible_to(ticket_id)
        self._liwan_require(*(capabilities or (READ, REQUESTS_READ)), company=ticket.company_id)
        return ticket

    @api.model
    def _liwan_visible_to(self, ticket_id):
        """The ticket inside the caller's visibility (404 otherwise), with no capability check of its own."""
        domain = Domain('id', '=', ticket_id) & self.env['liwan.helpdesk.visibility']._liwan_domain()
        ticket = self.env['helpdesk.ticket'].search(domain, limit=1)
        if not ticket:
            raise LiwanAccessRule(NOT_FOUND, 'Ticket does not exist', status=404)
        return ticket

    @api.model
    def _liwan_reference(self, model, record_id, label, company=None):
        """A tenant reference row (team, category, type, channel, tag) visible in ``company``.

        ``company`` is the company that owns the subject: the session company for a new ticket, and the ticket's own
        company for every action on an existing one, so a supervisor working in a parent company cannot move a branch
        ticket onto a parent team.
        """
        company = company or self.env.company
        record = self.env[model].search([
            ('id', '=', record_id),
            '|', ('company_id', '=', False), ('company_id', '=', company.id),
        ], limit=1)
        if not record:
            raise invalid(self.env._('%s does not exist') % label, field='%s_id' % label)
        return record

    @api.model
    def _liwan_staff(self, users):
        """The internal users among ``users`` who may work the desk (assignee, team member, leader): never vendor support,
        which administers it and does none of the tenant's work."""
        service = self.env['liwan.access.service']
        return users.filtered(lambda user: not user.share and not service._liwan_is_vendor_support(user))

    @api.model
    def _liwan_assignee(self, user_id, company=None):
        user = self._liwan_staff(self.env['res.users'].search([('id', '=', user_id)], limit=1))
        if not user or (company or self.env.company) not in user.company_ids:
            raise not_eligible(self.env._('the assignee is not an internal user of the company'), 'assignee_id')
        return user

    @api.model
    def _liwan_stage_for(self, ticket, stage_id):
        stage = self.env['helpdesk.ticket.stage'].search([
            ('id', '=', stage_id),
            '|', ('company_id', '=', False), ('company_id', '=', ticket.company_id.id),
        ], limit=1)
        if not stage:
            raise invalid(self.env._('the stage does not exist'), field='stage_id')
        if ticket.team_id and stage.team_ids and ticket.team_id not in stage.team_ids:
            raise invalid(self.env._('the stage does not belong to the ticket team'), field='stage_id')
        return stage

    @api.model
    def _liwan_default_stage(self, team, company, *, closed=False):
        """The first open (or closed) stage a ticket of ``team`` lands on.

        A ticket with a team takes the team's applicable stages, and a teamless one takes the stages of ``company``. In
        both cases only ``company`` counts - the company that owns the ticket, never the session company, which is a
        parent company while its supervisor acts on a branch ticket. Only a new ticket, whose company is the session
        company, hands that company in.

        Ordered explicitly: the engine returns its applicable stages in its own order, which is not the sequence the
        tenant arranged, so an unsorted pick would close a ticket in the engine's "Cancelled" instead of the tenant's
        own closed stage.
        """
        stages = team._get_applicable_stages() if team else self.env['helpdesk.ticket.stage'].search(
            [('company_id', 'in', [False, company.id])])
        # A team is resolved in the ticket's company, so its own set can only add that company's stages to the shared
        # engine ones: a team of another company never yields its stage here.
        stages = stages.filtered(lambda item: not item.company_id or item.company_id == company)
        # A stage of the company itself wins the tie against a shared engine stage of the same sequence: the tenant's
        # own set is what its screens offer, and the engine's shared rows are the ones its hook parks on the team.
        stage = stages.sorted(lambda item: (
            item.sequence, 0 if item.company_id else 1, item.id,
        )).filtered(lambda item: item.closed == closed)[:1]
        if not stage:
            raise invalid(
                'the %s has no %s stage' % ('team' if team else 'company', 'closed' if closed else 'open'),
                field='stage_id',
            )
        return stage

    @api.model
    def _liwan_notify(self, ticket, user, body, key):
        if not user or user == self.env.user or not user.partner_id:
            return
        self.env['liwan.notify.service']._liwan_deliver(
            ticket._name, ticket.id, ASSIGNED_KIND, user.partner_id, body, key=key,
            values={'subject': ticket.display_name},
        )

    # ------------------------------------------------------------------ create

    @api.model
    def _liwan_create(self, values):
        """Create a ticket from an agent (on behalf of somebody) or an employee (their own request)."""
        company = self.env.company
        keys = self._liwan_keys(company)
        agent = WRITE in keys
        requester = REQUESTS_CREATE in keys
        if not agent and not requester:
            raise forbidden()
        settings = self._liwan_settings(company)
        subject = values.get('subject')
        if not isinstance(subject, str) or not subject.strip() or len(subject.strip()) > MAX_SUBJECT:
            raise invalid(self.env._('subject is required and at most %d characters' % MAX_SUBJECT), field='subject')
        description = values.get('description')
        if not isinstance(description, str) or not description.strip() or len(description) > MAX_DESCRIPTION:
            raise invalid(self.env._('description is required and at most %d characters' % MAX_DESCRIPTION),
                          field='description')
        if values.get('customer_id') and not agent:
            raise forbidden(self.env._('only an agent opens a ticket for a customer'))
        if values.get('assignee_id') and not ASSIGN in keys:
            raise forbidden(self.env._('assigning the ticket to somebody needs the assign capability'))
        team = self._liwan_reference('helpdesk.ticket.team', values['team_id'], 'team') \
            if values.get('team_id') else settings.default_team_id
        if not team:
            raise invalid(self.env._('a ticket needs a team'), field='team_id')
        ticket_values = {
            'name': subject.strip(),
            'description': plaintext2html(description.strip()),
            'company_id': company.id,
            'team_id': team.id,
            'stage_id': self._liwan_default_stage(team, company).id,
            'priority': values.get('priority') or settings.default_priority,
            'channel_id': self._liwan_reference('helpdesk.ticket.channel', values['channel_id'],
                                                'channel').id if values.get('channel_id') else False,
        }
        if values.get('category_id'):
            ticket_values['category_id'] = self._liwan_reference(
                'helpdesk.ticket.category', values['category_id'], 'category').id
        if values.get('type_id'):
            ticket_values['type_id'] = self._liwan_reference('helpdesk.ticket.type', values['type_id'],
                                                             'type').id
        if values.get('tag_ids'):
            tags = self.env['helpdesk.ticket.tag'].browse(values['tag_ids']).exists()
            if len(tags) != len(values['tag_ids']):
                raise invalid(self.env._('a tag does not exist'), field='tag_ids')
            ticket_values['tag_ids'] = [(6, 0, tags.ids)]
        if values.get('customer_id'):
            partner = self.env['liwan.customers.service']._liwan_resolve(customer_id=values['customer_id'])
            ticket_values['partner_id'] = partner.id
        else:
            ticket_values['partner_id'] = self.env.user.partner_id.id
            ticket_values['liwan_requester_user_id'] = self.env.user.id
        # An agent takes the ticket they open; a request, or a ticket vendor support opens, waits for whoever dispatches it.
        assignee = None
        if agent:
            assignee = self._liwan_assignee(values['assignee_id']) if values.get('assignee_id') \
                else self._liwan_staff(self.env.user)
        ticket_values['user_id'] = assignee.id if assignee else False
        # The customer's page token exists from the first moment: the ticket detail is a read-only route and may
        # not write it later, so a link is never a request that mutates the record it displays.
        ticket_values['liwan_portal_token'] = secrets.token_urlsafe(32)
        ticket = self.env['helpdesk.ticket'].create(ticket_values)
        self._liwan_mail_ack(ticket)
        if ticket.user_id:
            self._liwan_notify(ticket, ticket.user_id, self.env._(
                '%(actor)s assigned you the ticket %(ticket)s',
                actor=self.env.user.name, ticket=ticket.display_name), key='%s:%s:%s' % (
                    ASSIGNED_KIND, ticket.id, ticket.user_id.partner_id.id))
        return ticket

    # ------------------------------------------------------------------ change

    @api.model
    def _liwan_update(self, ticket, values):
        company = ticket.company_id
        self._liwan_require(WRITE, company=company)
        keys = self._liwan_keys(company)
        changes = {}
        if 'subject' in values:
            subject = values['subject']
            if not isinstance(subject, str) or not subject.strip() or len(subject.strip()) > MAX_SUBJECT:
                raise invalid(self.env._('subject is required and at most %d characters' % MAX_SUBJECT), field='subject')
            changes['name'] = subject.strip()
        if 'description' in values:
            description = values['description']
            if not isinstance(description, str) or not description.strip() or len(description) > MAX_DESCRIPTION:
                raise invalid(self.env._('description is required and at most %d characters' % MAX_DESCRIPTION),
                              field='description')
            changes['description'] = plaintext2html(description.strip())
        if 'priority' in values:
            if values['priority'] not in PRIORITIES:
                raise invalid(self.env._('unknown priority'), field='priority')
            changes['priority'] = values['priority']
        for name, model, field in (
            ('category_id', 'helpdesk.ticket.category', 'category'),
            ('type_id', 'helpdesk.ticket.type', 'type'),
            ('channel_id', 'helpdesk.ticket.channel', 'channel'),
            ('team_id', 'helpdesk.ticket.team', 'team'),
        ):
            if name not in values:
                continue
            # The edit form always names the team, so only a real move needs the assign capability.
            if name == 'team_id' and ASSIGN not in keys and (values[name] or False) != (ticket.team_id.id or False):
                raise forbidden(self.env._('moving the ticket to another team needs the assign capability'))
            changes[name] = self._liwan_reference(model, values[name], field, company).id if values[name] else False
        if 'tag_ids' in values:
            tags = self.env['helpdesk.ticket.tag'].browse(values['tag_ids']).exists()
            if len(tags) != len(values['tag_ids']):
                raise invalid(self.env._('a tag does not exist'), field='tag_ids')
            changes['tag_ids'] = [(6, 0, tags.ids)]
        if 'assignee_id' in values:
            if ASSIGN not in keys:
                raise forbidden(self.env._('assigning the ticket needs the assign capability'))
            changes['user_id'] = self._liwan_assignee(values['assignee_id'], company).id if values['assignee_id'] else False
        if 'related_ids' in values:
            related = self.env['helpdesk.ticket'].search([
                ('id', 'in', values['related_ids']), ('id', '!=', ticket.id),
                ('company_id', '=', ticket.company_id.id),
            ])
            if len(related) != len(set(values['related_ids'])):
                raise invalid(self.env._('a related ticket does not exist'), field='related_ids')
            changes['liwan_related_ticket_ids'] = [(6, 0, related.ids)]
        if not changes:
            return ticket
        previous_assignee = ticket.user_id
        ticket.write({**changes, 'liwan_last_activity_at': fields.Datetime.now()})
        if 'user_id' in changes and ticket.user_id and ticket.user_id != previous_assignee:
            self._liwan_notify(ticket, ticket.user_id, self.env._(
                '%(actor)s assigned you the ticket %(ticket)s',
                actor=self.env.user.name, ticket=ticket.display_name), key='%s:%s:%s' % (
                    ASSIGNED_KIND, ticket.id, ticket.user_id.partner_id.id))
        return ticket

    @api.model
    def _liwan_assign(self, ticket, user_id):
        """Assign to somebody (``user_id``) or release the ticket (``None``)."""
        self._liwan_require(ASSIGN, company=ticket.company_id)
        if user_id is None:
            ticket.write({'user_id': False, 'liwan_last_activity_at': fields.Datetime.now()})
            return ticket
        user = self._liwan_assignee(user_id, ticket.company_id)
        if ticket.user_id != user:
            ticket.write({'user_id': user.id, 'liwan_last_activity_at': fields.Datetime.now()})
            self._liwan_notify(ticket, user, self.env._(
                '%(actor)s assigned you the ticket %(ticket)s',
                actor=self.env.user.name, ticket=ticket.display_name), key='%s:%s:%s' % (
                    ASSIGNED_KIND, ticket.id, user.partner_id.id))
        return ticket

    @api.model
    def _liwan_move_stage(self, ticket, stage_id):
        company = ticket.company_id
        self._liwan_require(WRITE, company=company)
        stage = self._liwan_stage_for(ticket, stage_id)
        if stage.closed:
            self._liwan_require(CLOSE, company=company)
        elif ticket.stage_id.closed:
            self._liwan_check_reopen(ticket)
        ticket.write({'stage_id': stage.id, 'liwan_last_activity_at': fields.Datetime.now()})
        return ticket

    @api.model
    def _liwan_close(self, ticket):
        self._liwan_require(CLOSE, company=ticket.company_id)
        if ticket.stage_id.closed:
            raise LiwanAccessRule(CONFLICT, 'the ticket is already closed', status=409)
        ticket.write({'stage_id': self._liwan_default_stage(ticket.team_id, ticket.company_id, closed=True).id,
                      'liwan_last_activity_at': fields.Datetime.now()})
        return ticket

    @api.model
    def _liwan_check_reopen(self, ticket):
        """The rules of leaving a closed stage, shared by the reopen route and a stage move out of a closed stage."""
        self._liwan_require(CLOSE, company=ticket.company_id)
        days = self._liwan_settings(ticket.company_id).reopen_days
        closed_at = ticket.closed_date or ticket.write_date
        if days and closed_at and fields.Datetime.now() - closed_at > timedelta(days=days):
            raise invalid(self.env._('the ticket can no longer be reopened'))

    @api.model
    def _liwan_reopen(self, ticket):
        self._liwan_require(CLOSE, company=ticket.company_id)
        if not ticket.stage_id.closed:
            raise LiwanAccessRule(CONFLICT, 'the ticket is not closed', status=409)
        self._liwan_check_reopen(ticket)
        ticket.write({'stage_id': self._liwan_default_stage(ticket.team_id, ticket.company_id).id,
                      'liwan_last_activity_at': fields.Datetime.now()})
        return ticket

    @api.model
    def _liwan_merge(self, target, source_ids):
        """Merge duplicate tickets into ``target``: attachments, tags and a note move, the sources close as duplicates."""
        self._liwan_require(MERGE, company=target.company_id)
        if target.stage_id.closed:
            raise LiwanAccessRule(CONFLICT, self.env._('a closed ticket cannot absorb others'), status=409)
        if not source_ids or any(type(item) is not int or item <= 0 for item in source_ids):
            raise invalid(self.env._('name at least one ticket to merge'), field='source_ids')
        sources = self.env['helpdesk.ticket'].search([
            ('id', 'in', source_ids), ('id', '!=', target.id),
            *self.env['liwan.helpdesk.visibility']._liwan_domain(),
        ])
        if len(sources) != len(set(source_ids)):
            raise invalid(self.env._('a ticket to merge does not exist or is out of reach'), field='source_ids')
        if any(source.company_id != target.company_id for source in sources):
            raise invalid(self.env._('tickets of another company cannot be merged'), field='source_ids')
        tags = target.tag_ids | sources.mapped('tag_ids')
        attachments = self.env['ir.attachment'].search([
            ('res_model', '=', 'helpdesk.ticket'), ('res_id', 'in', sources.ids), ('type', '=', 'binary'),
        ])
        closed_stage = self._liwan_default_stage(target.team_id, target.company_id, closed=True)
        for source in sources:
            source_attachments = attachments.filtered(lambda item: item.res_id == source.id)
            source_attachments.write({'res_id': target.id})
            source.write({
                'duplicate_id': target.id,
                'tag_ids': [(6, 0, tags.ids)],
                'stage_id': closed_stage.id,
            })
            source.message_post(
                body=plaintext2html(self.env._('Merged into %(ticket)s', ticket=target.display_name)),
                message_type='comment', subtype_xmlid='mail.mt_note', author_id=self.env.user.partner_id.id,
            )
        if tags:
            target.write({'tag_ids': [(6, 0, tags.ids)]})
        target.message_post(
            body=plaintext2html(self.env._('Merged tickets: %(tickets)s', tickets=', '.join(
                source.display_name for source in sources))),
            message_type='comment', subtype_xmlid='mail.mt_note', author_id=self.env.user.partner_id.id,
        )
        return target

    @api.model
    def _liwan_comment(self, ticket, body, internal=False):
        """Post a public reply or an internal note; the requester may answer their own ticket.

        A reply of vendor support is sent and signed by name like any other, but it is not the desk's first response.
        """
        keys = self._liwan_keys(ticket.company_id)
        agent = WRITE in keys
        own_request = (
            REQUESTS_READ in keys and ticket.liwan_requester_user_id == self.env.user
        )
        if not agent and not own_request:
            raise forbidden()
        if internal and not agent:
            raise forbidden(self.env._('only an agent writes an internal note'))
        text = body.strip() if isinstance(body, str) else ''
        if not text or len(text) > MAX_COMMENT:
            raise invalid(self.env._('body is required and at most %d characters' % MAX_COMMENT), field='body')
        subtype = 'mail.mt_note' if internal else 'mail.mt_comment'
        message = ticket.message_post(
            body=plaintext2html(text), message_type='comment', subtype_xmlid=subtype,
            author_id=self.env.user.partner_id.id,
        )
        if agent and not internal:
            self._liwan_mail_reply(ticket, message)
        values = {'liwan_last_activity_at': fields.Datetime.now()}
        if agent and not internal and not ticket.liwan_first_response_at and self._liwan_staff(self.env.user):
            values['liwan_first_response_at'] = fields.Datetime.now()
        ticket.write(values)
        return ticket

    @api.model
    def _liwan_mail_reply(self, ticket, message):
        """Email an agent's public reply to the requester, when the company's ``requester_reply_mail`` is on.

        The text carries the ticket number, the reply itself and the page link, and never the ticket's subject or
        description.
        """
        if not self.env['liwan.helpdesk.settings']._liwan_for(ticket.company_id).requester_reply_mail:
            return self.env['mail.mail']
        greet_ar, greet_en = self._liwan_greeting(ticket)
        company = ticket.company_id.name
        return self._liwan_mail_customer(
            ticket, REPLY_MAIL_KIND,
            f'رد على طلبك {ticket.number} / Reply to your request {ticket.number}',
            f'{greet_ar} رد جديد من {company} على طلبك {ticket.number}.',
            f'{greet_en} {company} replied to your request {ticket.number}.',
            content=Markup(html_sanitize(message.body)),
        )

    @api.model
    def _liwan_mail_ack(self, ticket):
        """Email the requester that the ticket was created, when the company's ``requester_ack_mail`` is on.

        Called once by each path that creates a ticket for somebody else (``_liwan_create`` and the intake), right
        after the create and in the same transaction, so a rolled-back ticket leaves no queued mail. An employee's own
        request is not mailed (``_liwan_mail_customer`` skips an internal user). The text holds the ticket number, the
        "what happens next" of the ticket's request type when it has one, and the page link; never its subject or
        description.
        """
        if not self.env['liwan.helpdesk.settings']._liwan_for(ticket.company_id).requester_ack_mail:
            return self.env['mail.mail']
        greet_ar, greet_en = self._liwan_greeting(ticket)
        company = ticket.company_id.name
        next_ar = next_en = ''
        if ticket.liwan_request_type:
            row = self.env['liwan.helpdesk.request.type']._liwan_for(ticket.company_id, ticket.liwan_request_type)
            next_ar, next_en = f' {row._liwan_next_step(ARABIC)}', f' {row._liwan_next_step(ENGLISH)}'
        return self._liwan_mail_customer(
            ticket, ACK_MAIL_KIND,
            f'استلمنا طلبك {ticket.number} / We received your request {ticket.number}',
            f'{greet_ar} استلمت {company} طلبك ورقمه {ticket.number}.{next_ar}',
            f'{greet_en} {company} received your request {ticket.number}.{next_en}',
        )

    @api.model
    def _liwan_greeting(self, ticket):
        """The Arabic and English openings of a customer mail.

        A ticket an integration key opened (it holds the requester's email) goes to an address the caller chose, so it
        is greeted by no name: none of the caller's free text may reach that address.
        """
        name = not ticket.liwan_requester_email and (ticket.partner_id.name or ticket.partner_name)
        return (f'مرحبًا {name}،', f'Hello {name},') if name else ('مرحبًا،', 'Hello,')

    @api.model
    def _liwan_requester_address(self, ticket):
        """The normalized address the customer mails go to, or ``None`` when there is none.

        A ticket an integration key opened (it holds the requester's email) mails that person only: an address that
        is not one deliverable address as typed (letter case aside) means no mail, never the customer contact's
        address. Any other ticket mails the contact's, else the ticket's own, when that is deliverable.
        """
        raw = ticket.liwan_requester_email
        if raw:
            # Normalizing extracts an address out of a longer string; mail only the one that was typed.
            address = email_normalize(raw)
            return address if deliverable_email(address) and address.lower() == raw.strip().lower() else None
        address = email_normalize(ticket.partner_id.email or '' if ticket.partner_id else ticket.partner_email or '')
        return address if deliverable_email(address) else None

    @api.model
    def _liwan_mail_stage(self, ticket):
        """Email the customer that the ticket moved to its current stage, as the company's ``customer_stage_mail`` allows.

        ``every_change`` mails any move, ``closed_only`` only a move into a closed stage, ``off`` none. A closed stage is
        the ``helpdesk.closed`` kind and any other stage ``helpdesk.stage_changed``. The text names the ticket's subject,
        except on a ticket an integration key opened, whose subject is the caller's text.
        """
        policy = self.env['liwan.helpdesk.settings']._liwan_for(ticket.company_id).customer_stage_mail
        if policy == 'off' or (policy == 'closed_only' and not ticket.stage_id.closed):
            return self.env['mail.mail']
        reference = ticket.number if ticket.liwan_requester_email else f'{ticket.number}: {ticket.name}'
        company, stage = ticket.company_id.name, ticket.stage_id.name
        closed = ticket.stage_id.closed
        kind = CLOSED_MAIL_KIND if closed else STAGE_MAIL_KIND
        rendered = self.env['liwan.message.template.registry']._liwan_render_email(
            kind,
            {
                'company': company or '',
                'number': ticket.number or '',
                'reference': reference or '',
                'stage': stage or '',
            },
            company=ticket.company_id,
        )
        if rendered is not None:
            return self._liwan_mail_customer(
                ticket,
                kind,
                rendered['subject'],
                None,
                None,
                body_ar_html=rendered['body_ar_html'],
                body_en_html=rendered['body_en_html'],
            )
        greet_ar, greet_en = self._liwan_greeting(ticket)
        return self._liwan_mail_customer(
            ticket, kind,
            (f'تم إغلاق طلبك {ticket.number} / Your request {ticket.number} is closed' if closed
             else f'تغيّرت حالة طلبك {ticket.number} / Your request {ticket.number} changed status'),
            f'{greet_ar} أصبحت حالة طلبك {reference} لدى {company} «{stage}».',
            f'{greet_en} the status of your request {reference} at {company} is now "{stage}".',
        )

    @api.model
    def _liwan_mail_customer(
        self, ticket, kind, subject, ar, en, content=Markup(''), *, body_ar_html=None, body_en_html=None,
    ):
        """Queue one bilingual email of ``kind`` about ``ticket`` to its customer through the tenant mail contract.

        ``ar`` then ``en``, each followed by ``content`` (sanitized HTML) and the customer's own page link when the page
        is on, never an Odoo link. Nothing is queued, and the caller's operation is never refused, when the application
        is off, the ticket has no address (the requester's when an integration key named one, else the contact's, else the ticket's own), the customer is an internal
        user, the workspace may not act outward (not paid up, suspended or expired), or the tenant has no sender or may
        not send now. The caller has checked the capability.
        """
        send = self.env['liwan.mail.send']
        none = send.env['mail.mail']
        address = self._liwan_requester_address(ticket)
        if not address:
            return none
        # An address an integration key named belongs to that person, not to the customer contact: the contact's
        # users are then not read (the key's machine identity may not), and no internal user is mailed this way.
        if not ticket.liwan_requester_email and ticket.partner_id.user_ids:
            return none
        entitlement = self.env['liwan.entitlement.service'].with_company(ticket.company_id)
        if not entitlement._liwan_may_act_outward() or not send._liwan_sender_or_refusal()[0]:
            return none
        try:
            entitlement.require_read('helpdesk.enabled')
            link = self.env['liwan.helpdesk.portal']._liwan_link(ticket)
        except MissingError:
            link = None
        except LiwanAccessRule:
            return none
        link_markup = Markup('<p><a href="{link}">{link}</a></p>').format(link=link) if link else Markup('')
        if body_ar_html is not None or body_en_html is not None:
            sections = []
            if body_ar_html and str(body_ar_html).strip():
                sections.append(Markup('<div dir="rtl">{body}{content}{link}</div>').format(
                    body=body_ar_html, content=content, link=link_markup,
                ))
            if body_en_html and str(body_en_html).strip():
                sections.append(Markup('<div dir="ltr">{body}{content}{link}</div>').format(
                    body=body_en_html, content=content, link=link_markup,
                ))
            if not sections and (content or link_markup):
                sections.append(Markup('<div dir="rtl">{content}{link}</div>').format(
                    content=content, link=link_markup,
                ))
            body = Markup('<hr/>').join(sections)
        else:
            body = Markup(
                '<div dir="rtl"><p>{ar}</p>{content}{link}</div><hr/><div dir="ltr"><p>{en}</p>{content}{link}</div>',
            ).format(ar=ar, en=en, content=content, link=link_markup)
        try:
            return send._liwan_send(
                ticket._name, ticket.id, kind, [address], subject, body,
            )
        except (LiwanMailRefused, ValidationError) as error:
            _logger.warning('helpdesk ticket %s mail %s not queued: %s', ticket.id, kind, error)
            return none

    # ------------------------------------------------------------------ read helpers

    @api.model
    def _liwan_description(self, ticket):
        return html2plaintext(ticket.description or '')
