# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from .common import list_page, parse_choice, require_capability
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_feature,
)
from odoo.addons.liwan_api.controllers.vat import check_vat
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_finance.models.approval_control import lock
from odoo.addons.liwan_finance.models.res_partner import FINANCE_PARTNER_MARKER
from odoo.addons.liwan_finance.serializers.parsing import require_nonempty
from odoo.addons.liwan_finance.serializers.partner import (
    dump_partner_detail,
    dump_partners,
    parse_partner_create,
    parse_partner_patch,
)

PARTNER_KINDS = {'customer': 'customer_rank', 'vendor': 'supplier_rank'}
# What liwan.customers.service writes of a partner; Finance writes the rest under its own marker.
IDENTITY_KEYS = ('name', 'is_company')
# The company documents Finance accepts, as liwan.customers.service names them (the state has no such key).
DOCUMENT_WIRE_KEYS = {'vat': 'tax_number', 'company_registry': 'commercial_registration'}
ADDRESS_WIRE_KEYS = ('street', 'city', 'country_id')


def company_partners_domain(company=None):
    """The customers and vendors of the pinned companies: the commercial parties of liwan_customers.

    A party is never a user's partner, a company's partner or an employee work contact, so those stay out
    without being named. The pinned request set: a parent session reads its branches' parties, a branch session
    only its own, and the shared (company-less) ones, which the default customer sharing creates.
    """
    domain = [
        ('liwan_party', '=', True),
        '|', ('company_id', '=', False), ('company_id', 'in', request.env.companies.ids),
    ]
    if company is not None:
        domain += request.env['res.partner']._check_company_domain(company)
    return domain


def find_partner(partner_id):
    partner = request.env['res.partner'].with_context(active_test=False).search(
        [('id', '=', partner_id), *company_partners_domain()], limit=1,
    )
    if not partner:
        raise MissingError(request.env._('res.partner %(id)s does not exist', id=partner_id))
    return partner


def _rank(partner, kind, flag):
    """The customer/supplier rank for a flag: an existing positive rank is kept, so invoicing history survives."""
    rank = partner[PARTNER_KINDS[kind]] if partner else 0
    return (rank or 1) if flag else 0


def _global_record(model, record_id, field):
    """A country or state: shared reference data, not company-scoped."""
    record = request.env[model].browse(record_id).exists()
    if not record:
        raise ApiError(422, 'invalid', f'{field} does not reference an existing record', field=field)
    return record


def _relation(parsed, field, model, current):
    """The record a body names for ``field`` (None clears it), or ``current`` when it is absent."""
    if field not in parsed:
        return current
    return _global_record(model, parsed[field], field) if parsed[field] else request.env[model]


def _identity(parsed):
    """The identity values of a parsed body, which liwan.customers.service writes."""
    return {key: parsed[key] for key in IDENTITY_KEYS if key in parsed}


def _without_unchanged_documents(partner, parsed):
    """``parsed`` of a contact without the document and address keys that equal what it already shows.

    The form sends the changed fields, and the country and state together when either changed. A contact shows its
    company's documents, so a value it already shows writes nothing (and starts no stock sync) and is not reported as
    the change. Texts compare trimmed and as empty when null, relations by id.
    """
    if not partner.parent_id:
        return parsed
    shown = {key: (partner[key] or '').strip() for key in (*DOCUMENT_WIRE_KEYS, 'street', 'city')}
    shown.update({key: partner[key].id for key in ('state_id', 'country_id')})
    return {
        key: value for key, value in parsed.items()
        if key not in shown or (value or type(shown[key])()) != shown[key]
    }


def _finance_field(service_field, address_keys):
    """The Finance key of a field named by the customers service: ``address`` is the first address key given and
    ``address.<key>`` is that key itself."""
    wire_fields = {wire: key for key, wire in DOCUMENT_WIRE_KEYS.items()}
    if address_keys:
        wire_fields['address'] = address_keys[0]
    field = service_field.removeprefix('address.')
    return wire_fields.get(field, field)


def _refuse_contact_documents(partner, parsed):
    """A contact keeps no company document or address of its own: stock would push the value up onto its parent company.

    liwan.customers.service owns that rule and its message; it is asked about the keys of ``parsed`` under its own
    names, and its refusal is re-raised on Finance's own field name.
    """
    if not partner.parent_id:
        return
    documents = {wire: parsed[key] for key, wire in DOCUMENT_WIRE_KEYS.items() if key in parsed}
    address_keys = [key for key in ADDRESS_WIRE_KEYS if key in parsed]
    if address_keys:
        documents['address'] = {key: parsed[key] for key in address_keys}
    try:
        request.env['liwan.customers.service']._liwan_document_values(documents, request.env.company, partner)
    except LiwanAccessRule as refusal:
        raise ApiError(
            refusal.status, refusal.code, refusal.message, field=_finance_field(refusal.field, address_keys),
        ) from refusal
    if 'state_id' in parsed:
        raise ApiError(422, 'invalid', 'state_id belongs to the commercial party, not to a contact', field='state_id')


def _require_taxes_authority(parsed):
    """Setting or clearing the manual fiscal position needs finance.taxes.manage besides partners.manage (even on null)."""
    if 'fiscal_position_id' in parsed:
        require_capability('finance.taxes.manage')


def _partner_values(parsed, partner=None):
    """The accounting values of the parsed keys, which Finance writes itself.

    A new partner defaults to the current company's country, so the VAT check has a country to validate against;
    the state must belong to the partner's country. The company of a new partner is the customers service's.
    """
    if 'fiscal_position_id' in parsed:
        if partner and partner.commercial_partner_id != partner:
            raise ApiError(
                422, 'invalid',
                'fiscal_position_id can only be set on the commercial partner, not a child contact',
                field='fiscal_position_id',
            )
    values = {
        key: value for key, value in parsed.items()
        if key not in ('customer', 'vendor', 'state_id', 'country_id', 'fiscal_position_id', 'non_resident', *IDENTITY_KEYS)
    }
    if 'fiscal_position_id' in parsed:
        position_id = parsed['fiscal_position_id']
        if position_id is None:
            values['property_account_position_id'] = False
        else:
            Position = request.env['account.fiscal.position']
            position = Position.with_context(active_test=False).search(
                [('id', '=', position_id), *Position._check_company_domain(request.env.company)], limit=1,
            )
            if position:
                lock(position)
                position.invalidate_recordset(['active'])
            if not position or not position.active:
                raise ApiError(
                    422, 'invalid',
                    'fiscal_position_id must reference an active fiscal position of this company',
                    field='fiscal_position_id',
                )
            values['property_account_position_id'] = position.id
    for kind, field in PARTNER_KINDS.items():
        if kind in parsed:
            values[field] = _rank(partner, kind, parsed[kind])
    country = _relation(parsed, 'country_id', 'res.country', partner.country_id if partner else request.env.company.country_id)
    state = _relation(parsed, 'state_id', 'res.country.state', partner.state_id if partner else request.env['res.country.state'])
    if state and state.country_id != country:
        raise ApiError(422, 'invalid', 'state_id does not belong to the partner country', field='state_id')
    if not partner or 'country_id' in parsed:
        values['country_id'] = country.id
    if 'state_id' in parsed:
        values['state_id'] = state.id
    if 'vat' in parsed or 'country_id' in parsed:
        check_vat(country, parsed.get('vat', partner.vat if partner else ''), parsed.get('name', partner.name if partner else ''))
    return values


def _require_shared_party_authority(partner):
    """A shared party (no company) is every branch's: its tax residence is declared with ``finance.partners.manage`` in the
    root company too, read from the root's own session."""
    if partner.company_id:
        return
    root = request.env.company.root_id
    if root == request.env.company:
        return
    allowed = root in request.env.user.company_ids and request.env['liwan.access.service'].with_company(root)._liwan_has_capability(
        request.env.user, 'finance.partners.manage', company=root,
    )
    if not allowed:
        raise ApiError(403, 'forbidden', 'declaring a shared party non-resident needs the root company partner right',
                       field='non_resident')


def _write_non_resident(partner, parsed):
    """Declare the tax residence through the customers service, the one writer of a party.

    Only a declaration needs the shared party authority: setting the flag, or changing it. A value that changes nothing
    (``false`` on a new party included) is accepted from a branch alone."""
    if 'non_resident' not in parsed:
        return
    if parsed['non_resident'] or partner.liwan_non_resident != parsed['non_resident']:
        _require_shared_party_authority(partner)
    request.env['liwan.customers.service']._liwan_set_non_resident(partner, parsed['non_resident'])


def _write_accounting(partner, values):
    """Write Finance's own fields of a party under the Finance marker of the liwan_core write guard."""
    if values:
        # CE commercial sync propagates commercial fields (including property_account_position_id and vat)
        # to child contacts belonging to the same commercial entity.
        sync_targets = partner | request.env['res.partner'].with_context(active_test=False).search([
            ('id', 'child_of', partner.ids), ('commercial_partner_id', '=', partner.commercial_partner_id.id),
        ])
        with marked(request.env, {FINANCE_PARTNER_MARKER: sync_targets.ids}):
            partner.with_company(request.env.company).write(values)


class FinancePartnerController(http.Controller):

    @http.route('/api/v1/finance/partners', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def list_partners(self, **_):
        require_capability('finance.partners.read')
        args = request.httprequest.args
        archived = parse_choice(args.get('archived'), {'true', 'false'}, 'archived') == 'true'
        domain = [*company_partners_domain(), ('active', '=', not archived)]
        kind = parse_choice(args.get('kind'), PARTNER_KINDS, 'kind')
        if kind:
            domain.append((PARTNER_KINDS[kind], '>', 0))
        query = (args.get('q') or '').strip()
        if query:
            domain += ['|', '|', ('name', 'ilike', query), ('vat', 'ilike', query), ('company_registry', 'ilike', query)]
        return list_page('res.partner', domain, dump_partners)

    @http.route('/api/v1/finance/partners/<int:partner_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def get_partner(self, partner_id):
        require_capability('finance.partners.read')
        return dump_partner_detail(find_partner(partner_id))

    @http.route('/api/v1/finance/partners', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def create_partner(self, **payload):
        require_capability('finance.partners.manage')
        parsed = parse_partner_create(payload)
        _require_taxes_authority(parsed)
        values = _partner_values(parsed)
        identity = _identity(parsed)
        partner = request.env['liwan.customers.service']._liwan_create(identity)
        _write_non_resident(partner, parsed)
        _write_accounting(partner, values)
        written = {**identity, **values, **({'non_resident': True} if 'non_resident' in parsed else {})}
        request.env['liwan.finance.audit.event']._liwan_log('partner_created', partner, fields_written=written)
        return request.make_json_response(dump_partner_detail(partner), status=201)

    @http.route('/api/v1/finance/partners/<int:partner_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def patch_partner(self, partner_id, **payload):
        require_capability('finance.partners.manage')
        partner = find_partner(partner_id)
        require_nonempty(payload)
        parsed = _without_unchanged_documents(partner, parse_partner_patch(payload))
        _require_taxes_authority(parsed)
        _refuse_contact_documents(partner, parsed)
        values = _partner_values(parsed, partner)
        identity = _identity(parsed)
        request.env['liwan.customers.service']._liwan_update(partner, identity)
        _write_non_resident(partner, parsed)
        _write_accounting(partner, values)
        written = {**identity, **values, **({'non_resident': True} if 'non_resident' in parsed else {})}
        request.env['liwan.finance.audit.event']._liwan_log('partner_changed', partner, fields_written=written)
        return dump_partner_detail(partner)

    @http.route('/api/v1/finance/partners/<int:partner_id>/archive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def archive_partner(self, partner_id, **_):
        require_capability('finance.partners.manage')
        partner = find_partner(partner_id)
        request.env['liwan.customers.service']._liwan_archive(partner)
        request.env['liwan.finance.audit.event']._liwan_log('partner_archived', partner)
        return dump_partner_detail(partner)

    @http.route('/api/v1/finance/partners/<int:partner_id>/unarchive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def unarchive_partner(self, partner_id, **_):
        require_capability('finance.partners.manage')
        partner = find_partner(partner_id)
        request.env['liwan.customers.service']._liwan_restore(partner)
        request.env['liwan.finance.audit.event']._liwan_log('partner_unarchived', partner)
        return dump_partner_detail(partner)
