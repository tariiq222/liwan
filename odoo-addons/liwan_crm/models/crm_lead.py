# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.tools import email_normalize

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

NAME_MAX = 200
EMAIL_MAX = 254
# The engine field holding an opportunity's company-defined custom values
# (liwan_api.serializers.properties translates it to the `properties` wire shape).
PROPERTIES_FIELD = 'lead_properties'
DUPLICATE_PHONE = 'duplicate phone'
# Stable machine code in `details.reason` of the 422 on `phone`; the UI translates it.
DUPLICATE_PHONE_REASON = 'duplicate_phone'


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    # Tracked per the spec: stage, agent, contact name, phone, email and lost reason are tracked by
    # stock crm; source, package, final price and discount are tracked here.
    source_id = fields.Many2one(tracking=True)
    liwan_package_id = fields.Many2one(
        'product.template', string='Package', index='btree_not_null', ondelete='restrict', tracking=True,
    )
    liwan_list_price = fields.Monetary(string='Package price', currency_field='company_currency')
    liwan_discount_percent = fields.Float(string='Discount (%)', tracking=True)
    liwan_final_price = fields.Monetary(string='Final price', currency_field='company_currency', tracking=True)
    # One source of truth: the expected revenue is the final price.
    expected_revenue = fields.Monetary(compute='_compute_expected_revenue', store=True, readonly=True)
    liwan_attempt_count = fields.Integer(string='Calls in this cycle', default=0, copy=False)
    liwan_next_call_at = fields.Datetime(string='Next call', index='btree_not_null', copy=False)
    liwan_cycle = fields.Integer(string='Recycle count', default=0, copy=False)
    liwan_recycle_at = fields.Datetime(string='Recycle on', index='btree_not_null', copy=False)
    liwan_needs_manager = fields.Boolean(string='Needs a manager decision', index=True, copy=False)
    liwan_import_batch_id = fields.Many2one(
        'liwan.crm.import.batch', string='Import batch', index='btree_not_null', ondelete='set null', copy=False,
    )
    # The custom fields the company defines for every opportunity of that company (Odoo's native
    # properties engine). The definition is a company record, so the fields are shared by the company
    # and not by a team; the engine reads the definition elevated, so an agent needs no extra ACL.
    lead_properties = fields.Properties(
        'Properties', definition='company_id.liwan_lead_properties_definition', copy=True,
    )
    liwan_reference_ids = fields.One2many('liwan.crm.lead.reference', 'lead_id', string='References')

    # One phone per company among OPEN opportunities (active and neither won nor lost): a closed one is history, so a
    # returning customer gets a new opportunity. The existence check answers early; this index decides under concurrency.
    _liwan_phone_company_unique = models.UniqueIndex(
        "(company_id, phone_sanitized) WHERE phone_sanitized IS NOT NULL AND active AND won_status = 'pending'",
        DUPLICATE_PHONE,
    )
    _liwan_discount_range = models.Constraint(
        'CHECK(liwan_discount_percent BETWEEN 0 AND 100)', 'the discount is between 0 and 100 percent',
    )
    _liwan_list_price_positive = models.Constraint(
        'CHECK(liwan_list_price >= 0)', 'the package price cannot be negative',
    )
    _liwan_final_price_positive = models.Constraint(
        'CHECK(liwan_final_price >= 0)', 'the final price cannot be negative',
    )

    @api.depends('liwan_final_price')
    def _compute_expected_revenue(self):
        for lead in self:
            lead.expected_revenue = lead.liwan_final_price

    @api.model
    def _liwan_is_duplicate_phone(self, error):
        """Whether a UniqueViolation ``error`` comes from the one-phone-per-company index."""
        return error.diag.constraint_name == type(self)._liwan_phone_company_unique.full_name(self)

    @api.model
    def _liwan_find_duplicate(self, phone_e164, company):
        """Whether an OPEN opportunity of ``company`` (active, neither won nor lost) has this phone.

        The answer is a boolean only: no record, id or agent leaves this method, because the
        matching opportunity may be hidden from the caller by the visibility policy.
        """
        return bool(self._liwan_duplicate_phones([phone_e164], company))

    @api.model
    def _liwan_duplicate_phones(self, phones_e164, company):
        """The subset of ``phones_e164`` held by an OPEN opportunity of ``company``, in one query; phones only, as above."""
        if not phones_e164:
            return set()
        domain = [('company_id', '=', company.id), ('phone_sanitized', 'in', list(phones_e164)), ('won_status', '=', 'pending')]
        return set(self.sudo().search_fetch(domain, ['phone_sanitized']).mapped('phone_sanitized'))

    @api.model
    def _liwan_duplicate_phone_error(self):
        return ApiError(422, 'invalid', DUPLICATE_PHONE, field='phone', details={'reason': DUPLICATE_PHONE_REASON})

    def _inverse_email_from(self):
        """Stock copies a lead's edited email onto its partner. A customer's identity is written only by
        liwan.customers.service, never by a lead edit: the customer is left as it is. Replaces
        ``crm.lead._inverse_email_from``, the inverse of ``email_from`` (documented override, R9).

        Only this direction is cut. Stock still computes ``contact_name``, ``email_from`` and ``phone`` of a lead with a
        partner from that partner, so linking a lead to a customer sets them from the customer, and a later edit of the
        customer's email or phone rewrites them on the linked leads (its name does not: the contact name keeps the value
        copied at the link). Pinned in tests/test_crm_customer_link.py."""

    def _inverse_phone(self):
        """As ``_inverse_email_from``, for the phone: replaces ``crm.lead._inverse_phone``, the inverse of ``phone``.
        Without it a lead edit rewrites the phone of the customer it is linked to."""

    def _liwan_linked_customer(self):
        """The linked partner when it is an active party the caller sees, else no partner."""
        self.ensure_one()
        return self.env['liwan.customers.service']._liwan_visible_parties(self.partner_id)

    def _liwan_customer_values(self):
        """The identity of a new customer made from this lead: its contact name, phone, a valid email and its owner."""
        values = {'name': self.contact_name or self.name}
        if self.phone:
            values['phone'] = self.phone
        if self.email_from and email_normalize(self.email_from):
            values['email'] = self.email_from
        owner = self._liwan_customer_owner()
        if owner:
            values['owner_id'] = owner.id
        return values

    def _liwan_customer_owner(self):
        """Who is responsible for a new customer made from this lead: its agent, when the customers service accepts them as
        an owner. An agent it refuses (archived, vendor support, outside the working company) leaves the customer without
        one instead of blocking the link or the sale."""
        if not self.user_id:
            return self.user_id
        try:
            return self.env['liwan.customers.service']._liwan_owner(self.user_id.id)
        except LiwanAccessRule:
            return self.env['res.users']

    def _liwan_check_customer_company(self, customer):
        """422 ``invalid`` on ``customer_id`` unless this lead's company may use ``customer``: a shared one, one of its own
        or one of a company above it, by the rule stock checks at the write. A manager of a parent company who also works
        in its branches sees the branches' customers and could name one."""
        if not customer.filtered_domain(customer._check_company_domain(self.company_id)):
            message = self.env._('The customer belongs to another branch and cannot be linked to this opportunity.')
            raise ApiError(422, 'invalid', message, field='customer_id')

    def _liwan_link_customer(self, customer_id=None, create_new=False):
        """Link this lead to a customer, through liwan.customers.service as the caller; return it.

        A lead linked to an active party the caller sees keeps it: naming another is 409 ``already_linked``. A lead
        linked to a customer the caller cannot see (another branch's) is 409 ``already_linked`` whatever is asked, and
        nothing about that customer is revealed; a link to an archived customer is dead and is replaced. Otherwise
        ``customer_id`` names an existing customer, ``create_new`` asks for a new one, and without either a customer is
        made from the lead's data unless customers with its phone exist, which answers 409 ``conflict`` with them. The
        service never merges on its own. A caller who may not pick a customer is 403 ``forbidden`` first, so the answer
        never tells a hidden link from none.

        A customer of a company this lead's company may not use is 422 on ``customer_id``
        (``_liwan_check_customer_company``). The company is kept as it is: stock gives a lead with no agent and no team
        of a company the company of its customer, which is none for a shared customer, and nobody reads a lead without a
        company.
        """
        self.ensure_one()
        service = self.env['liwan.customers.service']
        service._liwan_require_pick()
        linked = self._liwan_linked_customer()
        if service._liwan_is_hidden(self.partner_id):
            raise ApiError(409, 'already_linked', 'the opportunity is already linked to a customer')
        if linked:
            if create_new or customer_id not in (None, linked.id):
                raise ApiError(409, 'already_linked', 'the opportunity is already linked to a customer')
            return linked
        values = None if customer_id is not None else self._liwan_customer_values()
        customer = service._liwan_resolve(customer_id=customer_id, values=values, create_new=create_new)
        self._liwan_check_customer_company(customer)
        with self.env.protecting([self._fields['company_id']], self):
            self.partner_id = customer
        return self.partner_id
