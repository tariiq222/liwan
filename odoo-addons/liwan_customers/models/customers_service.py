# Part of Odoo. See LICENSE file for full copyright and licensing details.
from markupsafe import Markup

from odoo import api, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import email_normalize

from .access_service import CUSTOMERS_READ
from .customers_settings import PROPERTIES_FIELD
from .res_partner import PARTY_CREATE_MARKER, PARTY_MARKER
from odoo.addons.base.models.res_partner import ADDRESS_FIELDS
from odoo.addons.liwan_api.serializers.image import parse_image
from odoo.addons.liwan_api.serializers.properties import parse_values, read_items
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.phone_validation.tools.phone_validation import phone_format

# Arabic-Indic (U+0660..) and Eastern Arabic-Indic (U+06F0..) digits read as ASCII digits.
ARABIC_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')
DEFAULT_PHONE_COUNTRY = 'base.sa'
NAME_MAX = 200
EMAIL_MAX = 254
# The identity values a caller gives for a new or an edited customer.
IDENTITY_KEYS = frozenset({'name', 'phone', 'email', 'is_company', 'parent_id', 'owner_id'})
# The texts of a commercial party's documents: ``{wire key: (res.partner field, max length)}``.
DOCUMENT_TEXTS = {
    'external_ref': ('ref', 64),
    'legal_name': ('liwan_legal_name', 256),
    'tax_number': ('vat', 32),
    'commercial_registration': ('company_registry', 32),
}
LOGO_FIELD = 'logo'
# The commercial numbers of a company that this API holds. Of ``res.partner._commercial_fields()`` only these are data of a
# party here; the others (industry, the company-dependent properties) are not, so a move leaves them alone. The address is
# stock's own ``ADDRESS_FIELDS`` and not ``_address_fields()``, which an installed localisation widens (l10n_sa_edi adds its
# building and plot numbers) beyond the columns this API holds and the write marker covers.
HELD_COMMERCIAL_FIELDS = frozenset({'vat', 'company_registry'})
ADDRESS_KEY = 'address'
# The texts of an address, each the res.partner field of the same name, and its country.
ADDRESS_TEXTS = ('street', 'street2', 'city', 'zip')
ADDRESS_TEXT_MAX = 128
ADDRESS_COUNTRY = 'country_id'
# The keys only a commercial party (no parent) carries, in the order a refusal names the first one given.
DOCUMENT_KEYS = (*DOCUMENT_TEXTS, ADDRESS_KEY, LOGO_FIELD)
# What a caller may give a customer: the identity, its documents and the values of the tenant's customer fields, as
# ``{key: value}``.
CUSTOMER_KEYS = IDENTITY_KEYS | {'properties'} | set(DOCUMENT_KEYS)
ORDER = 'name, id'
# Stock mails the new responsible user a link into the Odoo client, which LiwanOS closes.
QUIET = {'mail_auto_subscribe_no_notify': True}
# Adoption moves a legacy phone that does not validate into the partner's internal note, where staff still read it.
LEGACY_PHONE_NOTE = Markup('<p>Legacy phone, not a valid number: %s</p>')


def _refuse_invalid(field, message):
    """422 ``invalid`` on ``field``."""
    code = 'invalid'
    raise LiwanAccessRule(code, message, field=field, status=422)


def _document_text(value, field, limit):
    """``value`` trimmed, False when null or empty; 422 ``invalid`` on ``field`` when it is no text of at most
    ``limit`` characters."""
    if value is None:
        return False
    if not isinstance(value, str) or len(value.strip()) > limit or '\x00' in value:
        _refuse_invalid(field, f'{field} must be text of at most {limit} characters, or null')
    return value.strip() or False


def _refuse_phone():
    """422 ``invalid_phone`` on ``phone``."""
    code = 'invalid_phone'
    raise LiwanAccessRule(code, 'the phone number is not valid', field='phone', status=422)


class LiwanCustomersService(models.AbstractModel):
    """The only writer of a commercial party's identity on ``res.partner``.

    Every method runs as the caller: the technical group ``group_customers_party_writer`` gives the right to write a
    party, the record rules and the company fence decide which parties the caller sees, and the sharing setting
    decides the company of a new one. Errors are ``LiwanAccessRule`` with the status ``api_handler`` answers.
    """
    _name = 'liwan.customers.service'
    _description = 'LiwanOS customers service'
    _liwan_scope = 'global'

    # ---- registry hooks: consuming applications extend them through super() ----

    @api.model
    def _liwan_customers_feature_keys(self):
        """Feature keys that open /api/v1/customers; the routes are open while any of them is readable."""
        return ()

    @api.model
    def _liwan_customers_pick_capabilities(self):
        """Capability keys that may pick a customer inside the application's own action."""
        return ()

    @api.model
    def _liwan_can_pick(self):
        """Whether the caller holds ``customers.read`` or a registered pick capability in the current company."""
        service = self.env['liwan.access.service']
        return any(
            service._liwan_has_capability(self.env.user, key)
            for key in (CUSTOMERS_READ, *self._liwan_customers_pick_capabilities())
        )

    @api.model
    def _liwan_require_pick(self):
        """403 ``forbidden`` unless the caller may pick a customer (``_liwan_can_pick``)."""
        if not self._liwan_can_pick():
            code = 'forbidden'
            raise LiwanAccessRule(code, 'picking a customer is not allowed', status=403)

    @api.model
    def _liwan_link_ref(self, partner):
        """``{id, name}`` of the customer a record is linked to, for a caller who may pick one (``_liwan_can_pick``);
        none for another caller, whose view of a customer is the directory's gate, or when there is no ``partner``."""
        if not partner or not self._liwan_can_pick():
            return None
        return {'id': partner.id, 'name': partner.name}

    @api.model
    def _liwan_visible_parties(self, partners):
        """The active parties among ``partners`` the caller sees: a record's link to any other is read as no link."""
        return self.env['res.partner'].search([('id', 'in', partners.ids), ('liwan_party', '=', True)])

    @api.model
    def _liwan_is_hidden(self, partner):
        """Whether ``partner`` is set but the caller sees no record of it, archived included (another branch's customer).
        An archived or erased customer is a dead link and is not hidden: its record still replaces it."""
        if not partner:
            return False
        return not self.env['res.partner'].with_context(active_test=False).search_count([('id', '=', partner.id)])

    # ---- phone ----

    @api.model
    def _liwan_phone_country(self):
        """The country a number without a prefix is read in: the setting, else the root company's, else Saudi Arabia."""
        setting = self.env['liwan.customers.settings']._liwan_current().phone_country_id
        if setting:
            return setting
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        return root.country_id.with_env(self.env) or self.env.ref(DEFAULT_PHONE_COUNTRY)

    @api.model
    def _liwan_normalize_phone(self, raw, channel=False, country=None):
        """The E.164 form of ``raw``, or 422 ``invalid_phone`` on ``phone``.

        ``channel`` reads a messaging address (a WhatsApp number has no ``+``) as international. A number without a
        prefix is read in ``country``, else in the tenant's phone country.
        """
        if not isinstance(raw, str) or not raw.strip():
            _refuse_phone()
        number = raw.translate(ARABIC_DIGITS).strip()
        if channel and not number.startswith('+'):
            number = f'+{number}'
        country = country or self._liwan_phone_country()
        try:
            return phone_format(number, country.code, country.phone_code, force_format='E164', raise_exception=True)
        except UserError:
            _refuse_phone()

    # ---- reads ----

    @api.model
    def _liwan_candidates(self, phone, channel=False):
        """The active parties the caller can see whose phone is ``phone``, for a pick holder."""
        self._liwan_require_pick()
        number = self._liwan_normalize_phone(phone, channel=channel)
        return self.env['res.partner'].search(
            [('liwan_party', '=', True), ('phone_sanitized', '=', number)], order='name, id',
        )

    @api.model
    def _liwan_customer(self, customer_id, include_archived=False):
        """The party ``customer_id`` the caller can see (an archived one too with ``include_archived``), else 404."""
        partners = self.env['res.partner'].with_context(active_test=not include_archived)
        customer = partners.search([('id', '=', customer_id), ('liwan_party', '=', True)], limit=1)
        if not customer:
            code = 'not_found'
            raise LiwanAccessRule(code, 'the customer does not exist', status=404)
        return customer.with_context(active_test=True)

    @api.model
    def _liwan_directory_domain(self, query=None, archived=False, filters=()):
        """The domain of the directory list: the parties of one state matching ``query`` on name, phone or email, and
        the ``filters`` (domain leaves, such as the custom field filters)."""
        domain = [('liwan_party', '=', True), ('active', '=', not archived), *filters]
        if query:
            matches = [('name', 'ilike', query), ('phone', 'ilike', query), ('email', 'ilike', query)]
            number = self._liwan_phone_or_none(query)
            if number:
                matches.append(('phone_sanitized', '=', number))
            domain += ['|'] * (len(matches) - 1) + matches
        return domain

    @api.model
    def _liwan_search(self, query=None, archived=False, limit=50, offset=0, filters=()):
        """``(parties, total)`` the caller can see, for ``_liwan_directory_domain``."""
        domain = self._liwan_directory_domain(query, archived, filters)
        partners = self.env['res.partner'].with_context(active_test=False)
        return partners.search(domain, order=ORDER, limit=limit, offset=offset), partners.search_count(domain)

    @api.model
    def _liwan_pick_search(self, query=None, limit=50, offset=0):
        """``(parties, total)``: the active parties the caller can see whose name matches ``query``, for a pick holder
        (403 otherwise)."""
        self._liwan_require_pick()
        domain = self._liwan_directory_domain()
        if query:
            domain.append(('name', 'ilike', query))
        partners = self.env['res.partner']
        return partners.search(domain, order=ORDER, limit=limit, offset=offset), partners.search_count(domain)

    @api.model
    def _liwan_export_count(self, query=None, archived=False, filters=()):
        """How many parties ``_liwan_export_parties`` returns, counted without loading them."""
        domain = self._liwan_directory_domain(query, archived, filters)
        return self.env['res.partner'].with_context(active_test=False).search_count(domain)

    @api.model
    def _liwan_export_parties(self, query=None, archived=False, filters=()):
        """Every party the caller can see for ``_liwan_directory_domain``, in the order of the list."""
        domain = self._liwan_directory_domain(query, archived, filters)
        return self.env['res.partner'].with_context(active_test=False).search(domain, order=ORDER)

    @api.model
    def _liwan_single_match(self, number, company):
        """The one active party in the scope of ``company`` (no company, or ``company``) whose phone is the E.164
        ``number``; no party when none or more than one matches, so a shared number never names the wrong customer.

        Searched with the caller's own rights and not gated: the consuming application authorizes the caller.
        """
        found = self.env['res.partner'].search([
            ('liwan_party', '=', True), ('active', '=', True), ('phone_sanitized', '=', number),
            ('company_id', 'in', [False, company.id]),
        ], limit=2)
        return found if len(found) == 1 else found.browse()

    @api.model
    def _liwan_authenticated_single_match(self, address, company):
        """The one active party in the scope of ``company`` whose phone is the channel address ``address``, when the
        tenant enabled automatic linking and exactly one matches; otherwise no party.

        For a channel that authenticates the number (3.4: an inbound WhatsApp message), run by the system on a new
        contact. ``_liwan_single_match`` searches with the caller's own rights, so the caller must be the superuser: a
        staff request goes through ``_liwan_resolve`` and its candidates.
        """
        if not self.env.is_superuser():
            msg = 'use_liwan_customers_resolve: automatic linking runs in the system, never as a user'
            raise AccessError(msg)
        none = self.env['res.partner']
        if not self.env['liwan.customers.settings']._liwan_current().auto_link_single_match:
            return none
        number = self._liwan_phone_or_none(address, channel=True)
        return self._liwan_single_match(number, company) if number else none

    @api.model
    def _liwan_phone_or_none(self, raw, country=None, channel=False):
        """The E.164 form of ``raw`` when it is a valid phone, else None: a search text or a legacy number may be
        something else, and is then simply not read as a phone."""
        try:
            return self._liwan_normalize_phone(raw, channel=channel, country=country)
        except LiwanAccessRule:
            return None

    # ---- writes ----

    @api.model
    def _liwan_resolve(self, customer_id=None, values=None, create_new=False, suggested_owner=None):
        """The party an action works on.

        With ``customer_id``: that active party, or 404. With ``values``: a new party, unless parties with the same
        phone exist and ``create_new`` is false, which answers 409 ``conflict`` with ``details.candidates``.
        ``suggested_owner`` is for a new party only (``_liwan_create``); an existing one keeps its own.
        """
        self._liwan_require_pick()
        if customer_id is not None:
            return self._liwan_customer(customer_id)
        values = values or {}
        if values.get('phone') and not create_new:
            found = self._liwan_candidates(values['phone'])
            if found:
                code = 'conflict'
                raise LiwanAccessRule(
                    code, 'customers with this phone exist', status=409,
                    details={'candidates': [self._liwan_candidate_ref(partner) for partner in found]},
                )
        return self._liwan_create(values, suggested_owner)

    @api.model
    def _liwan_candidate_ref(self, partner):
        """What a pick holder may see of a party: its name and the last four digits of its phone (E.164, so digits)."""
        number = partner.phone_sanitized
        return {'id': partner.id, 'name': partner.name, 'phone_last4': number[-4:] if number else None}

    @api.model
    def _liwan_create(self, values, suggested_owner=None):
        """A new party from ``values`` (``name`` required; ``phone``, ``email``, ``is_company``, ``parent_id``,
        ``owner_id``, ``properties``).

        ``suggested_owner`` is the user the calling application would make responsible (the agent of an opportunity),
        given instead of ``owner_id``: the party takes them only when the caller could pick them, else it has no owner.
        An ``owner_id`` the caller could not pick is refused.
        """
        company = self._liwan_new_company()
        vals = self._liwan_identity_values(values, required=True, company=company)
        if suggested_owner:
            vals['user_id'] = self._liwan_pickable_owner(suggested_owner).id
        vals.update(liwan_party=True, company_id=company.id)
        with marked(self.env, {PARTY_CREATE_MARKER: [self.env.uid]}):
            return self.env['res.partner'].with_context(**QUIET).create(vals).with_env(self.env)

    @api.model
    def _liwan_check_party_kind(self, values):
        """422 ``invalid`` (``details.reason`` ``party_kind_not_allowed``) on ``is_company`` when a new top-level
        customer is not one of the kinds the tenant serves (``party_kinds``). A contact under a company is always
        accepted. For the directory's create route: customers an application creates inside its own action and every
        edit are not checked, because the setting decides the forms of new customers and never changes existing data."""
        kinds = self.env['liwan.customers.settings']._liwan_current().party_kinds
        if kinds == 'both' or values.get('parent_id') is not None:
            return
        if bool(values.get('is_company')) != (kinds == 'companies'):
            code = 'invalid'
            raise LiwanAccessRule(
                code, f'this tenant serves {kinds} only', field='is_company', status=422,
                details={'reason': 'party_kind_not_allowed'},
            )

    @api.model
    def _liwan_new_company(self):
        """The company a new party gets from the sharing setting: none (shared), or the current branch."""
        sharing = self.env['liwan.customers.settings']._liwan_current().sharing
        return self.env.company if sharing == 'branch' else self.env['res.company']

    @api.model
    def _liwan_update(self, customer, values):
        """Write the ``values`` given on ``customer`` (a party from ``_liwan_customer``); ``properties`` changes only
        the custom fields it names."""
        vals = self._liwan_identity_values(values, required=False, customer=customer, company=customer.company_id)
        if vals:
            self._liwan_write(customer, vals)
        return customer

    @api.model
    def _liwan_archive(self, customer):
        self._liwan_write(customer, {'active': False})
        return customer

    @api.model
    def _liwan_restore(self, customer):
        self._liwan_write(customer, {'active': True})
        return customer

    @api.model
    def _liwan_set_non_resident(self, party, value):
        """Declare whether the commercial ``party`` is non-resident for tax. Written as the caller, under the service marker.

        The fact belongs to the commercial root (a contact reads its root's), so ``party`` must be a visible active party
        that is its own commercial partner; ``value`` must be a bool. A contact may only lose a declaration of its own,
        made while it was a commercial root and kept after it was given a parent. The consuming application authorizes
        the caller."""
        if not isinstance(value, bool):
            _refuse_invalid('non_resident', 'non_resident must be true or false')
        visible = self.env['res.partner'].search([('id', '=', party.id), ('liwan_party', '=', True)])
        if len(party) != 1 or not visible:
            _refuse_invalid('non_resident', 'the party is not an active customer or vendor')
        if party.commercial_partner_id != party and (value or not party.liwan_non_resident):
            _refuse_invalid('non_resident', 'set non_resident on the commercial party, not on a contact')
        if party.liwan_non_resident != value:
            self._liwan_write(party, {'liwan_non_resident': value})
        return party

    @api.model
    def _liwan_write(self, customer, vals):
        with marked(self.env, {PARTY_MARKER: customer.ids}):
            customer.with_context(**QUIET).write(vals)

    @api.model
    def _liwan_identity_values(self, values, required, company, customer=None):
        """The ``res.partner`` values of the identity ``values`` of a party owned by ``company`` (empty when shared):
        checked, the phone normalised."""
        unknown = sorted(set(values) - CUSTOMER_KEYS)
        if unknown:
            _refuse_invalid(unknown[0], f'{unknown[0]} is not a customer field')
        vals = {}
        if required or 'name' in values:
            name = values.get('name')
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > NAME_MAX:
                _refuse_invalid('name', f'name is required, at most {NAME_MAX} characters')
            vals['name'] = name.strip()
        # None clears a field; any other value must be valid.
        if 'phone' in values:
            phone = values['phone']
            vals['phone'] = False if phone is None else self._liwan_normalize_phone(phone)
        if 'email' in values:
            email = values['email']
            if email is not None and (
                not isinstance(email, str) or len(email) > EMAIL_MAX or not email_normalize(email)
            ):
                _refuse_invalid('email', 'email is not a valid address')
            vals['email'] = False if email is None else email.strip()
        if 'is_company' in values:
            vals['is_company'] = bool(values['is_company'])
        if 'parent_id' in values:
            parent_id = values['parent_id']
            vals['parent_id'] = False if parent_id is None else self._liwan_parent(parent_id, company, customer).id
        if 'owner_id' in values:
            owner_id = values['owner_id']
            vals['user_id'] = False if owner_id is None else self._liwan_owner(owner_id).id
        elif vals.get('parent_id'):
            vals['user_id'] = self._liwan_owner_under_company(vals, customer).id
        if 'properties' in values:
            vals[PROPERTIES_FIELD] = self._liwan_property_values(values['properties'], customer)
        vals.update(self._liwan_document_values(values, company, customer))
        if customer and vals.get('parent_id'):
            if not customer.parent_id:
                # First: clearing the identity would not help a customer that owns documents.
                customer._liwan_refuse_join_with_documents(vals)
                self._liwan_check_becomes_contact(customer, vals)
            elif vals['parent_id'] != customer.parent_id.id:
                # The copies of the old company would otherwise be pushed up onto the new parent by stock.
                vals.update(dict.fromkeys(self._liwan_synced_copy_fields(customer), False))
        return vals

    @api.model
    def _liwan_document_values(self, values, company, customer=None):
        """The ``res.partner`` values of the documents in ``values``: reference, legal name, tax and registration
        numbers, address and logo. Only a commercial party (no parent, after this write) carries them: a party that
        already has a parent and keeps one refuses every document key, null included (clearing an address key on a contact
        would reach the parent's through stock); a party given its first parent in this write may only clear them. A reference
        another party of ``company`` (or a shared one) carries is refused before anything is written; the model's own
        check covers the parties the caller cannot see. A contact that becomes a customer of its own loses the numbers of
        its former company, unless ``values`` give it one."""
        vals = dict.fromkeys(HELD_COMMERCIAL_FIELDS, False) if self._liwan_becomes_customer(customer, values) else {}
        given = [key for key in DOCUMENT_KEYS if key in values]
        if not given:
            return vals
        vals.update({
            field: _document_text(values[key], key, limit)
            for key, (field, limit) in DOCUMENT_TEXTS.items() if key in values
        })
        address = self._liwan_address_values(values[ADDRESS_KEY]) if ADDRESS_KEY in values else {}
        vals.update(address)
        if LOGO_FIELD in values:
            vals['image_1920'] = parse_image(values[LOGO_FIELD], LOGO_FIELD)
        parent_id = values.get('parent_id', customer.parent_id.id if customer else None)
        if parent_id:
            if customer and not customer.parent_id:
                # Becoming a contact: it may only clear them, every value given is empty.
                refused = [
                    key for key in given
                    if (any(address.values()) if key == ADDRESS_KEY else vals['image_1920' if key == LOGO_FIELD else DOCUMENT_TEXTS[key][0]])
                ]
            else:
                refused = given
            if refused:
                _refuse_invalid(refused[0], f'{refused[0]} belongs to the commercial party, not to a contact')
        if ADDRESS_KEY in values and customer and customer.state_id and self._liwan_state_is_stale(customer, address):
            vals['state_id'] = False
        self.env['res.partner']._liwan_check_party_ref_free(vals.get('ref'), company, customer)
        if 'vat' in vals or ADDRESS_COUNTRY in vals:
            self._liwan_check_vat(vals, customer)
        return vals

    @api.model
    def _liwan_becomes_customer(self, customer, values):
        """Whether ``values`` make the contact ``customer`` a customer of its own: its parent is removed or it becomes a
        company."""
        if not customer or customer.commercial_partner_id == customer:
            return False
        return bool(values.get('is_company')) or values.get('parent_id', customer.parent_id.id) is None

    @api.model
    def _liwan_state_is_stale(self, customer, address):
        """Whether the ``address`` values given leave the state of ``customer`` without its country: the country changes
        or the whole address ends up empty."""
        country = address.get(ADDRESS_COUNTRY, customer.country_id.id)
        if (country or False) != (customer.country_id.id or False):
            return True
        return not any(address.get(key, customer[key]) for key in (*ADDRESS_TEXTS, ADDRESS_COUNTRY))

    @api.model
    def _liwan_check_vat(self, vals, customer=None):
        """422 ``invalid`` on ``tax_number`` when the stock check of the party's country (``_run_vat_checks``, which
        base_vat fills in when installed) refuses the tax number this write leaves. The write runs the same check; it
        runs here first so the refusal names its field."""
        partners = self.env['res.partner']
        if not hasattr(partners, '_run_vat_checks'):
            return
        vat = vals.get('vat', customer.vat if customer else False)
        if ADDRESS_COUNTRY in vals:
            country = self.env['res.country'].browse(vals[ADDRESS_COUNTRY])
        else:
            country = customer.country_id if customer else self.env['res.country']
        try:
            partners._run_vat_checks(country, vat)
        except ValidationError as error:
            _refuse_invalid('tax_number', str(error))

    @api.model
    def _liwan_synced_copy_fields(self, customer):
        """The fields of ``customer`` that stock keeps as copies of its company's: the commercial numbers this API holds
        and, for a contact only, the address (stock syncs the address of a child of type ``contact`` alone; the address of
        an adopted delivery or invoice child is its own)."""
        address = ADDRESS_FIELDS if customer.type == 'contact' else ()
        commercial = (name for name in self.env['res.partner']._commercial_fields() if name in HELD_COMMERCIAL_FIELDS)
        return (*address, *commercial)

    @api.model
    def _liwan_check_becomes_contact(self, customer, vals):
        """422 ``invalid`` on ``parent_id`` when a commercial party given a parent keeps any of its company identity (the
        reference, legal name, logo, tax number, registration, address and state) after this write."""
        identity = ('ref', 'liwan_legal_name', 'image_1920', *ADDRESS_FIELDS, *HELD_COMMERCIAL_FIELDS)
        stored = customer.with_context(bin_size=True)
        if any(vals.get(field, stored[field]) for field in identity):
            _refuse_invalid('parent_id', 'clear the company identity before making this customer a contact')

    @api.model
    def _liwan_address_values(self, address):
        """The ``res.partner`` values of the address keys given; the others stay unchanged."""
        if not isinstance(address, dict):
            _refuse_invalid(ADDRESS_KEY, 'address must be an object')
        unknown = sorted(set(address) - {*ADDRESS_TEXTS, ADDRESS_COUNTRY})
        if unknown:
            code = 'unknown_field'
            raise LiwanAccessRule(
                code, f'{unknown[0]} is not an address field', field=f'{ADDRESS_KEY}.{unknown[0]}', status=422,
            )
        vals = {
            key: _document_text(address[key], f'{ADDRESS_KEY}.{key}', ADDRESS_TEXT_MAX)
            for key in ADDRESS_TEXTS if key in address
        }
        if ADDRESS_COUNTRY in address:
            vals[ADDRESS_COUNTRY] = self._liwan_country(address[ADDRESS_COUNTRY])
        return vals

    @api.model
    def _liwan_country(self, country_id):
        """The id of an existing country for ``country_id``, False for null; 422 on ``address.country_id`` otherwise."""
        if country_id is None:
            return False
        field = f'{ADDRESS_KEY}.{ADDRESS_COUNTRY}'
        if isinstance(country_id, bool) or not isinstance(country_id, int) or country_id <= 0:
            _refuse_invalid(field, 'country_id must be a positive integer or null')
        if not self.env['res.country'].search_count([('id', '=', country_id)], limit=1):
            _refuse_invalid(field, 'the country does not exist')
        return country_id

    @api.model
    def _liwan_property_values(self, given, customer=None):
        """The value object to store: ``given`` (``{key: value}``, null clears a field) checked against the tenant's
        customer fields. The engine stores one object for the whole field, so an edit carries over the customer's other
        values."""
        parsed = parse_values(given, self.env['res.partner']._liwan_party_properties_definition())
        if not customer:
            return parsed
        values = {item['name']: item.get('value') for item in read_items(customer, PROPERTIES_FIELD)}
        return {**values, **parsed}

    @api.model
    def _liwan_parent(self, parent_id, company, customer=None):
        """A parent is an active company party the caller can see, never the customer itself, shared with at least
        everyone the customer is shared with: its company is unset or the customer's ``company``."""
        parent = self.env['res.partner'].search(
            [('id', '=', parent_id), ('liwan_party', '=', True), ('is_company', '=', True)], limit=1,
        )
        if not parent or parent == customer:
            _refuse_invalid('parent_id', 'the parent must be a company customer')
        if parent.company_id and parent.company_id != company:
            _refuse_invalid('parent_id', 'the parent must be shared with the customer')
        return parent

    @api.model
    def _liwan_owner(self, owner_id):
        """The user ``owner_id`` when the caller could pick them (``_liwan_pickable_owner``), else 422 ``invalid`` on
        ``owner_id``."""
        owner = self._liwan_pickable_owner(self.env['res.users'].browse(owner_id))
        if not owner:
            _refuse_invalid('owner_id', 'the owner must be an active employee of the working company')
        return owner

    @api.model
    def _liwan_pickable_owner(self, user):
        """``user`` when the people picker offers them to the caller, who may then make them responsible for a customer;
        else no user.

        The limit is the caller's own view: a holder of ``access.users.read`` (a system administrator) sees only the users
        homed in the working company (``rule_access_users_company``), so one homed in another branch is not pickable for
        them, although a colleague without that capability can pick the same person.
        """
        people = self.env['liwan.access.service']._liwan_people_domain()
        return self.env['res.users'].search([('id', 'in', user.ids), *people])

    @api.model
    def _liwan_owner_under_company(self, vals, customer=None):
        """The owner that a write ``vals`` naming a company and no owner leaves: the present one; for a person who has none
        and was not under that company, the company's when the caller could pick them; else no user.

        It is always written: at every write of ``parent_id``, the same one included, stock copies the company's owner to a
        person without one, whoever it is (an archived user too).
        """
        owner = customer.user_id if customer else self.env['res.users']
        is_company = vals.get('is_company', customer.is_company if customer else False)
        if owner or is_company or (customer and vals['parent_id'] == customer.parent_id.id):
            return owner
        return self._liwan_pickable_owner(self.env['res.partner'].browse(vals['parent_id']).user_id)

    # ---- migrations ----

    @api.model
    def _liwan_adopt(self, partners):
        """Make the partners a consumer created before this service into parties: ``(adopted, skipped)``.

        For a consumer's migration, which runs as the superuser. A family is decided at its root, the given partner
        whose parent is not given too: it is adopted with every contact under it when none of them is a user's
        partner, a company's partner or an employee work contact, and its parent, if any, is already a party.
        An adopted partner loses its company (establishment is the default sharing) and its phone is normalised in the
        partner's country, else the tenant's; a phone that does not validate moves into the partner's internal note.
        """
        if not self.env.is_superuser():
            msg = 'use_liwan_customers_migration: adopting partners runs in a migration'
            raise AccessError(msg)
        partners = partners.with_context(active_test=False)
        roots = partners.filtered(lambda partner: partner.parent_id not in partners)
        families = {root: partners.search([('id', 'child_of', root.id)]) for root in roots}
        everyone = partners.browse().union(*families.values())
        company_partners = self.env['res.company']._liwan_company_partner_ids(everyone.ids)
        excluded = everyone.filtered(
            lambda partner: partner.user_ids or partner.employee or partner.id in company_partners,
        )
        adopted = partners.browse()
        for root, family in families.items():
            parent = root.parent_id
            if not (family & excluded or (parent and not parent.liwan_party)):
                adopted |= family
        for partner in adopted:
            partner.write({'liwan_party': True, 'company_id': False, **self._liwan_adopted_phone(partner)})
        return adopted.with_context(active_test=True), (partners - adopted).with_context(active_test=True)

    @api.model
    def _liwan_adopted_phone(self, partner):
        """The phone values of an adopted partner: its number in E.164, or none with the number kept in its note."""
        if not partner.phone:
            return {}
        number = self._liwan_phone_or_none(partner.phone, country=partner.country_id or None)
        if number:
            return {'phone': number}
        return {'phone': False, 'comment': LEGACY_PHONE_NOTE % partner.phone + (partner.comment or '')}
