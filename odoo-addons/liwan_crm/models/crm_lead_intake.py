# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A lead intake: one inbound channel of a company, set up in the CRM settings.

An intake names where its leads come from (the source), who takes them, how a repeat submission is matched, and what a
visitor must pass first (a business email, a human check, rate limits). Keys of ``liwan_integrations_sa`` are bound to
one intake, and ``controllers/lead_intake.py`` is the one route that creates leads through them (spec section 12 of
``docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md``).
"""
import hashlib

from psycopg2.errors import UniqueViolation

from odoo import Command, api, fields, models
from odoo.exceptions import ConcurrencyError, UserError, ValidationError
from odoo.tools import plaintext2html

from odoo.addons.liwan_crm.models.crm_lead import NAME_MAX
from odoo.addons.liwan_integrations_sa.models.constants import TURNSTILE_PROVIDER

MODES = ('server', 'web_form')
SUBMISSION_PURPOSES = ('any', 'registration', 'quote')
DEDUPS = ('email', 'phone', 'email_or_phone')
EMAIL_DEDUPS = ('email', 'email_or_phone')
PHONE_DEDUPS = ('phone', 'email_or_phone')
HUMAN_CHECKS = ('off', 'turnstile')
RATE_LIMIT_RANGE = (1, 600)
PER_CLIENT_LIMIT_RANGE = (1, 60)
PHONE_RACE = 'the open lead that holds this phone is not visible to this snapshot yet; the request is replayed'
EMAIL_RACE = 'an open lead with this email was stored after this snapshot opened; the request is replayed'


def _selection(values):
    return [(value, value) for value in values]


class CrmLeadIntake(models.Model):
    _name = 'crm.lead.intake'
    _description = 'CRM lead intake'
    _liwan_scope = 'company'
    _order = 'name, id'
    # Its new leads go to this person, who then reads them whatever the visibility.
    _liwan_approval_fields = frozenset({'user_id'})
    _liwan_approval_open = {'active': 'A disabled intake takes no lead, so it gives none to anybody.'}

    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True, ondelete='cascade',
    )
    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    mode = fields.Selection(_selection(MODES), required=True)
    submission_purpose = fields.Selection(_selection(SUBMISSION_PURPOSES), required=True, default='any')
    source_id = fields.Many2one('utm.source', required=True, ondelete='restrict')
    team_id = fields.Many2one('crm.team', ondelete='set null')
    user_id = fields.Many2one('res.users', ondelete='set null')
    tag_ids = fields.Many2many('crm.tag', 'crm_lead_intake_tag_rel', 'intake_id', 'tag_id')
    dedup = fields.Selection(_selection(DEDUPS), required=True, default='email_or_phone')
    business_email_only = fields.Boolean()
    human_check = fields.Selection(_selection(HUMAN_CHECKS), required=True, default='off')
    rate_limit_per_minute = fields.Integer(required=True, default=60)
    per_client_limit_per_minute = fields.Integer(required=True, default=5)
    # Optimistic concurrency of the settings route, as ``liwan.crm.settings.revision``.
    revision = fields.Integer(required=True, default=1)

    _revision_positive = models.Constraint('CHECK(revision > 0)', 'a saved revision must be positive')
    _web_form_needs_human_check = models.Constraint(
        "CHECK(mode <> 'web_form' OR human_check = 'turnstile')", 'a web form intake needs the Turnstile human check',
    )
    _server_needs_no_human_check = models.Constraint(
        "CHECK(mode <> 'server' OR human_check = 'off')", 'a server intake has no human check: its key is secret',
    )
    _rate_limit_range = models.Constraint(
        f'CHECK(rate_limit_per_minute BETWEEN {RATE_LIMIT_RANGE[0]} AND {RATE_LIMIT_RANGE[1]})',
        'the intake limit is 1 to 600 requests a minute',
    )
    _per_client_limit_range = models.Constraint(
        f'CHECK(per_client_limit_per_minute BETWEEN {PER_CLIENT_LIMIT_RANGE[0]} AND {PER_CLIENT_LIMIT_RANGE[1]})',
        'the per-client limit is 1 to 60 requests a minute',
    )

    @api.constrains('submission_purpose', 'mode', 'allow_sales_requests')
    def _check_submission_purpose(self):
        for intake in self:
            if intake.submission_purpose != 'any' and (intake.mode != 'server' or not intake.allow_sales_requests):
                raise ValidationError(self.env._('A restricted submission purpose requires a server intake with sales requests enabled.'))

    @api.constrains('name')
    def _check_name(self):
        for intake in self:
            if not 1 <= len((intake.name or '').strip()) <= NAME_MAX:
                raise ValidationError(self.env._('The intake name is 1 to %(maximum)s characters.', maximum=NAME_MAX))

    @api.constrains('company_id', 'team_id', 'user_id')
    def _check_company(self):
        for intake in self:
            if intake.team_id.company_id and intake.team_id.company_id != intake.company_id:
                raise ValidationError(self.env._('The team must belong to the intake\'s company.'))
            if intake.user_id and intake.company_id not in intake.user_id.company_ids:
                raise ValidationError(self.env._('The agent must belong to the intake\'s company.'))

    def write(self, vals):
        if 'mode' in vals and any(vals['mode'] != intake.mode for intake in self):
            raise UserError(self.env._('The mode of an intake is fixed at create.'))
        if 'company_id' in vals and any(vals['company_id'] != intake.company_id.id for intake in self):
            raise UserError(self.env._('The company of an intake is fixed at create.'))
        return super().write(vals)

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """Only an intake that already has an owner is fenced: naming its first one stays part of the setup."""
        held = self.browse() if vals is None and not deleted else self.filtered('user_id')
        super(CrmLeadIntake, held)._liwan_fence_approvals(vals, deleted=deleted)

    # --- the Turnstile connection ---

    @api.model
    def _liwan_turnstile_connection(self):
        """The usable Turnstile connection of the current company, or an empty recordset.

        Read as the caller: a CRM settings reader holds a read row on the connection (``security/ir.model.access.csv``),
        the machine identity of the lead route one of ``liwan_integrations_sa``, only for a Turnstile connection of its
        own company. Usable means connected: its probe passed and nobody disabled it.
        When a company has several, the one with the lowest id is used.
        """
        return self.env['liwan.integration.connection'].search([
            ('company_id', '=', self.env.company.id), ('provider', '=', TURNSTILE_PROVIDER), ('state', '=', 'connected'),
        ], order='id', limit=1)

    # --- the lead of a submission ---

    def _liwan_leads(self):
        """The ``crm.lead`` model in this intake's company, with the mail side effects of a visitor's lead switched off.

        The machine identity of the key (``group_integration_key``) holds read, create and write rows on ``crm.lead``
        (no delete) and a record rule that shows it the OPEN leads of the request's company, and lets it read, never
        write, the closed ones an intake created or matched (``security/crm_rules.xml``), so a repeat submission is
        matched, and merged into its lead, without elevation.
        """
        self.ensure_one()
        return self.env['crm.lead'].with_company(self.company_id).with_context(
            mail_auto_subscribe_no_notify=True, mail_create_nolog=True, mail_create_nosubscribe=True,
            tracking_disable=True,
        )

    def _liwan_find_open(self, email, phone):
        """The oldest OPEN lead (active, neither won nor lost) of the company the submission repeats, or none.

        ``email`` is normalized and ``phone`` is E.164; the intake's ``dedup`` says which of them match. The matching
        lead may be hidden from the visitor and from the key, so the answer never leaves the route.
        """
        self.ensure_one()
        matches = []
        if email and self.dedup in EMAIL_DEDUPS:
            matches.append(('email_normalized', '=', email))
        if phone and self.dedup in PHONE_DEDUPS:
            matches.append(('phone_sanitized', '=', phone))
        if not matches:
            return self.env['crm.lead']
        domain = [
            ('company_id', '=', self.company_id.id), ('won_status', '=', 'pending'),
            *(['|'] if len(matches) == 2 else []), *matches,
        ]
        return self._liwan_leads().search(domain, order='id', limit=1)

    def _liwan_touched_lead(self, lead_id):
        """The lead ``lead_id`` of the company that this intake created or matched, open or closed, or none.

        A lost lead is archived, so the archive filter is off. The record rules keep a lead of an erased customer from
        the key's identity (``security/crm_rules.xml``).
        """
        self.ensure_one()
        return self.env['crm.lead'].with_context(active_test=False).search([
            ('id', '=', lead_id), ('company_id', '=', self.company_id.id),
            '|', ('liwan_intake_id', '=', self.id), ('liwan_matched_intake_ids', 'in', self.ids),
        ], limit=1)

    def _liwan_newest_open_with_email(self, env, email):
        """The id (in a list) of the newest OPEN lead of the company with this normalized email, as seen by ``env``."""
        return env['crm.lead'].with_company(self.company_id.id).search([
            ('company_id', '=', self.company_id.id), ('won_status', '=', 'pending'), ('email_normalized', '=', email),
        ], order='id desc', limit=1).ids

    def _liwan_serialize_email(self, email):
        """Make overlapping submissions of one email (in this company) take their turns, and see each other's lead.

        Nothing in the database keeps two open leads from holding one email, so two requests that both find no match
        would both create. A transaction-scoped advisory lock keyed by the company and the email (no table is named)
        is taken before the match is read, WAITING when another request holds it, and kept until this request commits.
        Waiting is not enough at REPEATABLE READ: this request's snapshot predates the holder's commit, so its own match
        search cannot see the holder's lead. Once the lock is ours, a cursor of its own (a new snapshot, the same user and
        company, so the same ACLs and rules, no ``sudo()``) looks for the newest open lead with the email. A lead it sees
        and this snapshot does not is the holder's: ``ConcurrencyError`` makes Odoo's ``retrying`` replay the request in a
        snapshot that sees it. Nothing is created before the replay.
        """
        self.ensure_one()
        self.env.cr.execute(
            "SELECT pg_advisory_xact_lock(hashtext('liwan.crm.lead.intake.email'), hashtext(%s))",
            [f'{self.company_id.id}:{email}'],
        )
        with self.env.registry.cursor() as cr:
            fresh = self._liwan_newest_open_with_email(api.Environment(cr, self.env.uid, self.env.context), email)
        if fresh and fresh != self._liwan_newest_open_with_email(self.env, email):
            raise ConcurrencyError(EMAIL_RACE)

    def _liwan_merge(self, lead_id, submission):
        """Fill the empty fields of the open lead ``lead_id`` from ``submission`` and append the submission to it.

        A field that is set is never overwritten; the lead keeps this intake as one that matched it and gains the
        intake's tags. The text goes in as a plain-text message (escaped here), so what a visitor typed is never markup.
        A submission whose text is the one the lead took last adds no second note, so a visitor who repeats the same
        text cannot flood the lead's chatter.
        """
        lead = self._liwan_leads().browse(lead_id)
        wanted = {
            'contact_name': submission['name'], 'email_from': submission['email'], 'phone': submission['phone'],
            'partner_name': submission['company'],
        }
        if description := description_text(submission):
            wanted['description'] = plaintext2html(description)
        vals = {name: value for name, value in wanted.items() if value and not lead[name]}
        for name, value in vals.items():
            self._liwan_fill(lead, name, value)
        self._liwan_mark_match(lead)
        text = submission_text(submission)
        digest = text_digest(text)
        if lead.liwan_intake_digest != digest:
            # A notification, not a comment: Odoo refuses an internal comment to a share user (the machine identity), and a
            # public subtype would mail the lead's followers.
            lead.message_post(
                body=plaintext2html(text), message_type='notification', subtype_xmlid='mail.mt_note',
            )
            lead.liwan_intake_digest = digest
        return lead

    def _liwan_mark_match(self, lead):
        """Record this intake on a lead it matched (its creator is in ``liwan_intake_id`` already) and add its tags."""
        links = {}
        if self != lead.liwan_intake_id and self not in lead.liwan_matched_intake_ids:
            links['liwan_matched_intake_ids'] = [Command.link(self.id)]
        if missing_tags := self.tag_ids - lead.tag_ids:
            links['tag_ids'] = [Command.link(tag.id) for tag in missing_tags]
        if links:
            lead.write(links)

    def _liwan_fill(self, lead, name, value):
        """Write one empty field. A phone another open lead holds stays empty: one phone per open lead."""
        try:
            with self.env.cr.savepoint():
                lead.write({name: value})
                self.env.flush_all()
        except UniqueViolation as error:
            if name != 'phone' or not lead._liwan_is_duplicate_phone(error):
                raise

    def _liwan_lead_values(self, submission, stage_id):
        self.ensure_one()
        return {
            'name': submission['name'],
            'contact_name': submission['name'],
            'type': 'opportunity',
            'company_id': self.company_id.id,
            'email_from': submission['email'] or False,
            'phone': submission['phone'] or False,
            'partner_name': submission['company'] or False,
            'description': plaintext2html(text) if (text := description_text(submission)) else False,
            'source_id': self.source_id.id,
            'team_id': self.team_id.id,
            # Explicitly empty: stock defaults the agent to the creating user, here the machine identity.
            'user_id': False,
            'liwan_awaiting_distribution': True,
            'liwan_intake_id': self.id,
            'liwan_intake_digest': text_digest(submission_text(submission)),
            'tag_ids': [Command.set(self.tag_ids.ids)],
            'stage_id': stage_id,
        }

    def _liwan_submit(self, submission):
        """Store one validated submission: the id of the lead it created, or of the open lead it repeats.

        ``submission`` holds ``name``, ``email`` (normalized, or empty), ``phone`` (E.164, or empty), ``company``,
        ``message`` and ``page_url``. A repeat is merged into its lead; a new lead is created as the machine identity
        of the key, with the intake's source, team and tags, unassigned and awaiting distribution: the scheduled action
        (``models/crm_lead_awaiting.py``) gives it the intake's agent or the company's distribution. Runs in the key's company and in the caller's environment.
        """
        self.ensure_one()
        if submission['email'] and self.dedup in EMAIL_DEDUPS:
            self._liwan_serialize_email(submission['email'])
        found = self._liwan_find_open(submission['email'], submission['phone'])
        if found:
            return self._liwan_merge(found.id, submission).id
        leads = self._liwan_leads()
        values = self._liwan_lead_values(submission, leads._liwan_first_stage().id)
        try:
            with self.env.cr.savepoint():
                lead = leads.create(values)
                self.env.flush_all()
        except UniqueViolation as error:
            if not leads._liwan_is_duplicate_phone(error):
                raise
            # An open lead took this phone since the match was read (or the intake matches on email alone): the phone
            # is one fact per open lead, so the submission joins it.
            holder = leads.search([
                ('company_id', '=', self.company_id.id), ('won_status', '=', 'pending'),
                ('phone_sanitized', '=', submission['phone']),
            ], order='id', limit=1)
            if not holder:
                # The holder committed after this snapshot opened and cannot be read here: replay the request in a
                # snapshot that sees it (Odoo's ``retrying``), as ``liwan.crm.distribution`` does for its first row.
                raise ConcurrencyError(PHONE_RACE) from error
            return self._liwan_merge(holder.id, submission).id
        lead._liwan_request_distribution()
        return lead.id


def text_digest(text):
    """The SHA-256 of a submission's text, as stored on the lead (``liwan_intake_digest``)."""
    return hashlib.sha256(text.encode()).hexdigest()


def _text(submission, labels):
    lines = [f'{label}: {submission[key]}' for label, key in labels if submission[key]]
    if submission['message']:
        lines += ['', submission['message']]
    return '\n'.join(lines)


def submission_text(submission):
    """The submission as the plain text of the message a repeat leaves on its lead."""
    return _text(submission, (
        ('Name', 'name'), ('Email', 'email'), ('Phone', 'phone'), ('Company', 'company'), ('Page', 'page_url'),
    ))


def description_text(submission):
    """The page and the message of a submission: what a new lead keeps in its description. The person's name, email,
    phone and company already sit in the lead's own fields and are not repeated in free text."""
    return _text(submission, (('Page', 'page_url'),)).lstrip('\n')
