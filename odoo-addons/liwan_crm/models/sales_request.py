# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Consented sales requests and unresolved identity conflicts of an explicitly enabled server intake."""
from uuid import uuid4

from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import AccessError, ConcurrencyError, LockError

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_crm.models.crm_lead_intake import submission_text, text_digest

REQUEST_RACE = 'another transaction accepted this sales request; replay in a fresh snapshot'


class LiwanOSCrmSalesRequest(models.Model):
    _name = 'liwan.crm.sales.request'
    _description = 'CRM sales request'
    _liwan_scope = 'company'
    _check_company_auto = True
    _order = 'create_date desc, id desc'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    intake_id = fields.Many2one('crm.lead.intake', ondelete='set null', check_company=True)
    lead_id = fields.Many2one('crm.lead', ondelete='cascade', index=True, check_company=True)
    request_id = fields.Char(required=True)
    kind = fields.Selection([('registration', 'Registration'), ('quote', 'Quote')], required=True)
    state = fields.Selection(
        [('linked', 'Linked'), ('review', 'Review'), ('reviewed', 'Reviewed')], compute='_compute_state', store=True,
    )
    registration_name = fields.Char(required=True)
    registration_email = fields.Char()
    registration_phone = fields.Char()
    registration_company = fields.Char()
    request_company = fields.Char()
    activity = fields.Char()
    contact = fields.Selection([('registered', 'Registered'), ('alternate', 'Alternate')])
    contact_name = fields.Char()
    contact_mobile = fields.Char()
    reviewed_at = fields.Datetime(copy=False)
    # The cron writes this only after delivery, in the same transaction as the bell.
    notified_at = fields.Datetime(copy=False)
    last_notification_attempt_at = fields.Datetime(copy=False)

    _request_unique = models.Constraint('UNIQUE(company_id, request_id)', 'a sales request is accepted once per company')
    _pending_notification_idx = models.Index('(id) WHERE notified_at IS NULL')

    @api.depends('lead_id', 'reviewed_at')
    def _compute_state(self):
        for row in self:
            row.state = 'linked' if row.lead_id else 'reviewed' if row.reviewed_at else 'review'

    def write(self, values):
        if not self.env.su:
            raise AccessError(self.env._('Sales request details cannot be edited.'))
        return super().write(values)

    def _liwan_redact_contact(self, values):
        """The customer privacy hook clears only the fields attributed to its subject."""
        self.ensure_one()
        allowed = {'registration_email', 'registration_phone', 'contact_name', 'contact_mobile'}
        if set(values) - allowed or any(values.values()):
            raise AccessError(self.env._('Sales request details cannot be edited.'))
        if not self.env.su and not self.env['liwan.access.service']._liwan_has_capability(
            self.env.user, 'customers.erase', company=self.company_id,
        ):
            raise AccessError(self.env._('Customer erasure permission is required.'))
        if values and self.kind == 'registration':
            # A registration id is a digest of the submission, so an erased contact could be guessed back from it.
            # Quote ids are client UUIDs that terminal replay still needs.
            values = {**values, 'request_id': f'registration:erased:{uuid4().hex}'}
        return super().write(values)

    def _liwan_review(self):
        """An assigner acknowledges an unlinked conflict; the original facts remain immutable."""
        self.ensure_one()
        service = self.env['liwan.access.service']
        if not service._liwan_has_capability(self.env.user, 'crm.leads.assign', company=self.company_id):
            raise AccessError(self.env._('CRM assignment permission is required.'))
        if self.state != 'review':
            raise ApiError(409, 'conflict', 'this request no longer needs review')
        self.lock_for_update()
        super().write({'reviewed_at': fields.Datetime.now()})

    @api.model
    def _liwan_values(self, intake, submission):
        quote = submission.get('sales_request')
        return {
            'company_id': intake.company_id.id,
            'intake_id': intake.id,
            'request_id': quote['id'] if quote else f'registration:{text_digest(submission_text(submission))}',
            'kind': 'quote' if quote else 'registration',
            **{f'registration_{name}': submission[name] or False for name in ('name', 'email', 'phone', 'company')},
            'request_company': quote['company'] if quote else False,
            'activity': quote['activity'] if quote else False,
            'contact': quote['contact'] if quote else False,
            'contact_name': quote.get('contact_name', False) if quote else False,
            'contact_mobile': quote.get('contact_mobile', False) if quote else False,
        }

    @api.model
    def _liwan_existing(self, values):
        domain = [('company_id', '=', values['company_id']), ('request_id', '=', values['request_id'])]
        # This advisory lock names no Odoo table. A fresh cursor detects a winner outside our REPEATABLE READ snapshot.
        self.env.cr.execute(
            "SELECT pg_advisory_xact_lock(hashtext('liwan.crm.sales.request'), hashtext(%s))",
            [f"{values['company_id']}:{values['request_id']}"],
        )
        row = self.search(domain, limit=1)
        if not row:
            with self.env.registry.cursor() as cr:
                fresh = api.Environment(cr, self.env.uid, self.env.context)[self._name].search_count(domain, limit=1)
            if fresh:
                raise ConcurrencyError(REQUEST_RACE)
            return row
        if any(row[name] != value for name, value in values.items() if name not in ('company_id', 'intake_id')) or row.intake_id.id != values['intake_id']:
            raise ApiError(409, 'conflict', 'this request id was already accepted with different details')
        return row

    @api.model
    def _liwan_store(self, values, lead=None):
        if lead:
            try:
                lead.lock_for_update(allow_referencing=True)
            except LockError as error:
                raise ConcurrencyError(REQUEST_RACE) from error
        try:
            with self.env.cr.savepoint():
                row = self.create({**values, 'lead_id': lead.id if lead else False})
                self.env.flush_all()
        except UniqueViolation as error:
            raise ConcurrencyError(REQUEST_RACE) from error
        self.env['crm.lead']._liwan_request_distribution()
        return row

    @api.model
    def _liwan_deliver_pending(self):
        """Called by the already triggered distribution cron as root; the key's share identity never rings bells."""
        rows = self.search([('notified_at', '=', False)], order='last_notification_attempt_at asc nulls first, id', limit=100).try_lock_for_update()
        for row in rows:
            row.last_notification_attempt_at = fields.Datetime.now()
            with self.env['liwan.crm.followup']._liwan_isolated(f'sales request {row.id}'):
                if not self.env['liwan.entitlement.service'].with_company(row.company_id)._liwan_feature_write('crm.enabled'):
                    continue
                access = self.env['liwan.access.service']
                lead = row.lead_id
                if row.state == 'reviewed' or (lead and not lead.liwan_sales_hot):
                    row.notified_at = fields.Datetime.now()
                    continue
                eligible = self.env['liwan.crm.distribution']._liwan_eligible_agents(row.company_id)
                users = lead.user_id & eligible if lead else self.env['res.users']
                if not users:
                    users = access._liwan_users_with_capability(row.company_id, 'crm.leads.assign')
                users = users.filtered(lambda user: user.active and not access._liwan_is_vendor_support(user)
                                       and access._liwan_has_capability(user, 'crm.leads.read', company=row.company_id))
                if not users:
                    continue
                kind = 'crm.sales_request' if lead else 'crm.sales_review'
                for user in users:
                    self.env['liwan.notify.service']._liwan_deliver(
                        'crm.lead' if lead else self._name, lead.id if lead else row.id,
                        kind, user.partner_id, lead.name if lead else row.registration_name,
                        key=f'crm-sales-request:{row.id}:{user.partner_id.id}',
                    )
                row.notified_at = fields.Datetime.now()
        if self.search_count([('notified_at', '=', False), ('last_notification_attempt_at', '=', False)], limit=1):
            self.env['crm.lead']._liwan_request_distribution()


class CrmLeadSalesRequest(models.Model):
    _inherit = 'crm.lead'

    liwan_sales_request_ids = fields.One2many('liwan.crm.sales.request', 'lead_id', copy=False)
    # Stock priority is the one lifecycle fact. This stored projection supports ordering without a second mutable flag.
    liwan_sales_hot = fields.Boolean(compute='_compute_liwan_sales_hot', store=True, index=True)

    @api.depends('priority', 'liwan_sales_request_ids', 'active', 'won_status')
    def _compute_liwan_sales_hot(self):
        for lead in self:
            lead.liwan_sales_hot = bool(lead.active and lead.won_status == 'pending' and lead.priority == '3' and lead.liwan_sales_request_ids)

    def _liwan_heat_sales_request(self):
        self.ensure_one()
        now = fields.Datetime.now()
        self.write({'priority': '3', 'liwan_next_call_at': min(self.liwan_next_call_at, now) if self.liwan_next_call_at else now})

    def _liwan_clear_sales_priority(self):
        self.filtered('liwan_sales_hot').write({'priority': '0'})

    def write(self, values):
        result = super().write(values)
        closed = self.filtered(lambda lead: lead.priority == '3' and (not lead.active or lead.won_status != 'pending')
                               and lead.liwan_sales_request_ids)
        if closed:
            super(CrmLeadSalesRequest, closed).write({'priority': '0'})
        return result


class CrmLeadIntakeSalesRequest(models.Model):
    _inherit = 'crm.lead.intake'

    allow_sales_requests = fields.Boolean(default=False)

    _server_sales_requests = models.Constraint(
        "CHECK(NOT allow_sales_requests OR mode = 'server')", 'only a server intake can receive sales requests',
    )

    def _liwan_identity_conflict(self, submission):
        """The original registration phone anchors the match; never choose between different email/phone owners."""
        email, phone = submission['email'], submission['phone']
        if not email or not phone:
            return False
        leads = self._liwan_leads().search([
            ('company_id', '=', self.company_id.id), ('won_status', '=', 'pending'),
            '|', ('email_normalized', '=', email), ('phone_sanitized', '=', phone),
        ])
        phones = leads.filtered(lambda lead: lead.phone_sanitized == phone)
        if phones:
            return bool(leads - phones)
        return any(lead.phone_sanitized and lead.phone_sanitized != phone for lead in leads) or len(leads) > 1

    def _liwan_submit(self, submission):
        self.ensure_one()
        if not self.allow_sales_requests:
            return super()._liwan_submit(submission)
        service = self.env['liwan.crm.sales.request']
        values = service._liwan_values(self, submission)
        existing = service._liwan_existing(values)
        # Quote receipts stay terminal; a reviewed registration can be matched again after an identity repair.
        if existing and (existing.kind != 'registration' or existing.state != 'reviewed'):
            return existing.lead_id.id or None
        if submission['email']:
            self._liwan_serialize_email(submission['email'])
        if self._liwan_identity_conflict(submission):
            if not existing:
                service._liwan_store(values)
            return None
        lead_id = super()._liwan_submit(submission)
        if submission.get('sales_request'):
            lead = self._liwan_leads().browse(lead_id)
            service._liwan_store(values, lead)
            lead._liwan_heat_sales_request()
        return lead_id
