# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import is_marked_write
from odoo.addons.liwan_core.models.res_partner import PARTNER_CREATE_MARKER

# liwan.customers.service marks the parties it writes; the fields it may write through the marker.
PARTY_MARKER = 'liwan_customers.party_partner_ids'
# The identity of a party and its owner (user_id), which nobody else writes, and its documents (reference, legal name, tax and registry numbers,
# address, logo), which the service writes and an application may also write under its own marker (liwan_finance).
PARTY_GUARDED_FIELDS = frozenset({
    'name', 'phone', 'email', 'is_company', 'parent_id', 'user_id', 'active', 'liwan_party', 'properties',
    'liwan_non_resident',
})
PARTY_DOCUMENT_FIELDS = frozenset({
    'ref', 'liwan_legal_name', 'vat', 'company_registry', 'street', 'street2', 'city', 'zip', 'state_id', 'country_id',
    'image_1920',
})
PARTY_WRITE_FIELDS = PARTY_GUARDED_FIELDS | PARTY_DOCUMENT_FIELDS
# liwan.customers.privacy.hooks marks the parties it anonymises: the identity fields go through the service marker above, and
# these personal fields (address, tax and registry numbers, notes, image, tags) through this one, which the guard of liwan_core
# lets a protected actor write. Only the erase writes them under it.
PRIVACY_MARKER = 'liwan_customers.privacy_partner_ids'
PRIVACY_WRITE_FIELDS = frozenset({
    'street', 'street2', 'city', 'zip', 'state_id', 'country_id', 'vat', 'company_registry', 'website', 'function',
    'title', 'comment', 'company_name', 'ref', 'barcode', 'partner_latitude', 'partner_longitude', 'image_1920',
    'category_id', 'liwan_legal_name',
})
# A party's identity and the values of the tenant's customer fields: only the service writes them. company_id decides who shares the party, and phone_sanitized is what
# the candidate search matches, so neither is written around the service either.
PARTY_IDENTITY_FIELDS = PARTY_GUARDED_FIELDS | {'company_id', 'phone_sanitized'}
REF_TAKEN = 'this external reference is already used by another customer'
# liwan.customers.service marks the caller's uid while it creates a party: nobody else creates one.
PARTY_CREATE_MARKER = 'liwan_customers.party_create'
PARTY_WRITER_GROUP = 'liwan_customers.group_customers_party_writer'
# The fields that decide which customer (commercial partner) a contact belongs to.
CONTACT_LINK_FIELDS = frozenset({'parent_id', 'is_company'})
# The erase of one contact clears the copies stock keeps of its company's address and tax number; with this context key the
# write skips the sync up to the parent (it would write the parent as the caller, which the liwan_core guard refuses), and the
# parent keeps its own values.
SKIP_UPSTREAM_SYNC = 'liwan_customers.skip_upstream_sync'


def _refuse(operation, vals):
    """The stable machine-readable refusal of a party write or create outside liwan.customers.service."""
    msg = 'use_liwan_customers_service:res_partner_%s:%s' % (operation, ','.join(sorted(vals)))
    raise AccessError(msg)


class ResPartner(models.Model):
    _inherit = 'res.partner'

    # A commercial party (customer or vendor) created or adopted through liwan.customers.service, its contacts
    # included. Accounts and companies are never parties.
    liwan_party = fields.Boolean(index=True, copy=False)
    # The commercial party is not resident for tax: a declared fact, never guessed from its VAT number or country.
    # Kept on the commercial root only; a contact reads it from ``commercial_partner_id``.
    liwan_non_resident = fields.Boolean(string='Non-resident for tax', copy=False)
    # The registered legal name of a commercial party, when it differs from the name it trades under.
    liwan_legal_name = fields.Char(string='Legal name', copy=False)

    # The candidate search reads phone_sanitized: stock gives it no plain index.
    _liwan_phone_sanitized_index = models.Index('(phone_sanitized) WHERE phone_sanitized IS NOT NULL')
    # Two parties of one company, or two shared ones, never carry the same external reference, even under concurrent
    # writes. A shared party against a branch's one is checked by _check_party_ref_unique.
    _liwan_party_ref_unique = models.UniqueIndex(
        "(ref, COALESCE(company_id, 0)) WHERE liwan_party AND ref IS NOT NULL AND ref <> ''", REF_TAKEN,
    )

    @api.model
    def _liwan_marked_write_fields(self):
        return {
            **super()._liwan_marked_write_fields(), PARTY_MARKER: PARTY_WRITE_FIELDS, PRIVACY_MARKER: PRIVACY_WRITE_FIELDS,
        }

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            markers = self.env.cr.precommit.data
            through_service = self.env.uid in markers.get(PARTY_CREATE_MARKER, set())
            if any(vals.get('liwan_party') for vals in vals_list) and not through_service:
                _refuse('create', {'liwan_party'})
            # core's protected account create grants the one contact of a new account through check_access.
            account_contact = self.env.uid in markers.get(PARTNER_CREATE_MARKER, set())
            if not (through_service or account_contact) and self._liwan_party_writer_only('create'):
                _refuse('create', set().union(*vals_list))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.is_superuser():
            if (
                PARTY_IDENTITY_FIELDS.intersection(vals)
                and not is_marked_write(self, PARTY_MARKER, PARTY_IDENTITY_FIELDS | PARTY_DOCUMENT_FIELDS, vals)
                and ('liwan_party' in vals or any(self.mapped('liwan_party')))
            ):
                _refuse('write', vals)
            if not all(self.mapped('liwan_party')) and self._liwan_party_writer_only('write'):
                _refuse('write', vals)
        links = {}
        if CONTACT_LINK_FIELDS.intersection(vals):
            self._liwan_refuse_join_with_documents(vals)
            links = self._liwan_contact_links()
        result = super().write(vals)
        former = self._liwan_former_customers(links)
        if former:
            self._liwan_contacts_left(former)
        return result

    def _liwan_refuse_join_with_documents(self, vals):
        """422 ``customer_has_documents`` when writing ``vals`` makes a customer of ``self`` that owns financial documents a
        contact of a company: its first parent, or a company under a parent that stops being one. Stock would re-book the
        documents on the company. The message names no document: the caller may not be allowed to see any."""
        joining = self.filtered(
            lambda partner: partner.commercial_partner_id == partner
            and vals.get('parent_id', partner.parent_id.id) and not vals.get('is_company', partner.is_company),
        )
        if joining and joining._liwan_owns_documents():
            code = 'customer_has_documents'
            raise LiwanAccessRule(code, self.env._(
                'This customer has financial documents of its own, so it cannot become a contact of a company. Create a new '
                'contact under the company instead.',
            ))

    def _liwan_owns_documents(self):
        """Whether a customer of ``self`` (each its own commercial partner) has a financial document of its own, one made
        with a contact under it included. A cancelled document does not count; one in a company the caller cannot read does.
        False here: the owner of a kind of document extends it through ``super()``."""
        return False

    def _liwan_contact_links(self):
        """``{contact: (its parent, its customer)}`` of the contacts in ``self``; a customer is its own commercial partner
        and is left out."""
        return {
            partner: (partner.parent_id, partner.commercial_partner_id)
            for partner in self if partner.commercial_partner_id != partner
        }

    @api.model
    def _liwan_former_customers(self, links):
        """``{contact: the customer it left}`` once the contacts of ``links`` (``_liwan_contact_links``) were written.

        A contact left when its own parent or company flag changed and its customer with it; the contacts under it follow
        it, archived ones included. One that only follows a customer that became a contact did not leave it. The followers
        are searched elevated: stock moves the ones a record rule hides from the caller too. The keys are in the caller's
        environment.
        """
        former = {
            contact: customer for contact, (parent, customer) in links.items()
            if contact.commercial_partner_id != customer and (contact.is_company or contact.parent_id != parent)
        }
        partners = self.env['res.partner'].sudo().with_context(active_test=False)
        level = list(former)
        while level:
            level = partners.search([
                ('parent_id', 'in', [contact.id for contact in level]), ('is_company', '=', False),
                ('id', 'not in', [contact.id for contact in former]),
            ])
            former.update({contact.with_env(self.env): former[contact.parent_id] for contact in level})
        return former

    @api.model
    def _liwan_contacts_left(self, former):
        """Contacts left their customer in the write that just ended: ``former`` is ``{contact: the res.partner that was its
        commercial partner before}``. Called once per write, in the caller's own environment, and only when a contact left.
        The map may hold contacts the caller cannot read, so an override reads their fields with ``sudo()``.
        Nothing here: the owner of a document that names a contact extends it through ``super()``."""

    def _fields_sync(self, values):
        """Stock's sync, without its two writes up to the parent when ``SKIP_UPSTREAM_SYNC`` is set: only the children
        follow. It also skips stock's copy down from the parent (step 1), so the key is only for a write that sets no
        ``parent_id`` or ``type`` (the erase)."""
        if self.env.context.get(SKIP_UPSTREAM_SYNC):
            return self._children_sync(values)
        return super()._fields_sync(values)

    @api.model
    def _liwan_party_properties_definition(self):
        """The tenant's customer fields: the one definition of ``res.partner.properties``, as stock keeps it (a list of
        engine items, ``[]`` when none). Every internal user reads it; the rule of this addon limits that to this row."""
        return self.env['properties.base.definition']._get_definition_for_property_field(
            self._name, 'properties',
        ).properties_definition or []

    @api.model
    def _liwan_set_party_properties_definition(self, definition):
        """Replace the customer fields; the caller validated ``definition`` and checked ``customers.settings.manage``.

        Written as the caller: the ACL row and the rule of this addon open that one row to a settings manager.
        """
        self.env['properties.base.definition']._get_definition_for_property_field(
            self._name, 'properties',
        ).write({'properties_definition': definition})

    @api.model
    def _liwan_party_writer_only(self, operation):
        """Whether the caller may ``operation`` on res.partner only through the party writer group.

        Stock ``ir.model.access._get_access_groups`` gives the groups whose ACL rows grant the operation; the caller's
        groups (implied ones included) less the party writer are matched against them, read fresh on every call.
        """
        writer = self.env.ref(PARTY_WRITER_GROUP, raise_if_not_found=False)
        groups = set(self.env.user._get_group_ids())
        if not writer or writer.id not in groups:
            return False
        granting = self.env['ir.model.access']._get_access_groups(self._name, operation)
        return not granting.matches(groups - {writer.id})

    @api.constrains('liwan_party')
    def _check_party_is_not_an_account(self):
        # Runs elevated (_validate_fields), so archived users and every company's partner are seen.
        parties = self.filtered('liwan_party')
        if not parties:
            return
        if (
            parties.with_context(active_test=False).user_ids
            or self.env['res.company'].with_context(active_test=False).search_count(
                [('partner_id', 'in', parties.ids)], limit=1,
            )
        ):
            msg = 'liwan_party_account: a user or a company contact cannot be a customer'
            raise ValidationError(msg)

    @api.model
    def _liwan_check_party_ref_free(self, ref, company, party=None):
        """422 ``invalid`` on ``external_ref`` when another party (archived included) this env sees carries the
        non-empty ``ref`` and shares ``company`` with it, or either is shared (no company)."""
        if not ref:
            return
        domain = [('liwan_party', '=', True), ('ref', '=', ref)]
        if party:
            domain.append(('id', '!=', party.id))
        if company:
            domain.append(('company_id', 'in', [False, company.id]))
        if self.with_context(active_test=False).search_count(domain, limit=1):
            code = 'invalid'
            raise LiwanAccessRule(code, REF_TAKEN, field='external_ref', status=422)

    @api.constrains('ref', 'company_id', 'liwan_party')
    def _check_party_ref_unique(self):
        """The reference of a party is free across every branch: runs elevated (_validate_fields), so it also sees the
        parties the writer cannot (a shared party against another branch's one)."""
        for party in self.filtered('liwan_party'):
            party._liwan_check_party_ref_free(party.ref, party.company_id, party)
