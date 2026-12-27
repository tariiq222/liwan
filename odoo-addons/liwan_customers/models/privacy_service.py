# Part of Odoo. See LICENSE file for full copyright and licensing details.
import datetime

from odoo import api, fields, models
from odoo.exceptions import AccessError, LockError
from odoo.fields import Domain

from .privacy_hooks import (
    ACTION_RETAIN,
    ACTION_UNHANDLED,
    CORE_OWNER,
    NO_CUSTOMER_DATA,
    NO_CUSTOMER_DATA_PREFIXES,
    RECORDS_KEPT_BY_LAW,
    is_erased,
)
from .privacy_request import KIND_ERASE, KIND_EXPORT
from .privacy_token import token_hash
from odoo.addons.liwan_api.models.tenant_export_archive import OWNER_MODULE_PREFIXES
from odoo.addons.liwan_api.serializers.xlsx_export import Sheet, xlsx_bytes
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

HOOKS = 'liwan.customers.privacy.hooks'
TOKEN_TTL = datetime.timedelta(minutes=10)
SHEET_KEYS = frozenset({'key', 'title', 'header', 'rows'})
NOT_INCLUDED_SHEET = 'Not included'
HOOK_ITEM_KEYS = frozenset({'key', 'owner', 'action', 'count'})


def _refuse_token(message):
    """422 ``invalid_token``: the preview must be taken again."""
    code = 'invalid_token'
    raise LiwanAccessRule(code, message, field='token', status=422)


class LiwanCustomersPrivacyService(models.AbstractModel):
    """Privacy requests about one customer: the preview and the anonymising erase, and the subject export.

    The caller's capability is checked by the route (``customers.erase``, ``customers.privacy.export``: the built-in
    system administrator only); the customer is read through ``liwan.customers.service``, so a customer the caller
    cannot see is a 404 here exactly as on the directory routes. Everything runs as the caller.
    """
    _name = 'liwan.customers.privacy.service'
    _description = 'LiwanOS customers privacy service'
    _liwan_scope = 'global'

    @api.model
    def _liwan_subject(self, customer_id):
        """The customer (archived included) the caller can see and the parties it covers: it and its child contacts."""
        customer = self.env['liwan.customers.service']._liwan_customer(customer_id, include_archived=True)
        return customer, self.env[HOOKS]._liwan_subject_partners(customer)

    @api.model
    def _liwan_is_erased(self, customer):
        return is_erased(customer)

    # ---- erase ----

    @api.model
    def _liwan_erase_preview(self, customer_id):
        """The preview as a dict: ``items``, ``incomplete`` (``[{key, owner, reason}]``), ``empty_models``,
        ``not_covered`` (keys), ``erased``, ``reach`` (``{shared, covers_all}``) and the ``token`` the erase needs."""
        customer, partners = self._liwan_subject(customer_id)
        plan = self._liwan_plan(customer, partners)
        return {
            'items': plan['items'], 'incomplete': plan['incomplete'], 'empty_models': plan['empty'],
            'not_covered': [*self.env[HOOKS]._liwan_subject_not_covered(), *plan['kept_by_law']],
            'erased': self._liwan_is_erased(customer),
            'reach': plan['reach'], 'token': self._liwan_token(customer),
        }

    @api.model
    def _liwan_plan(self, customer, partners):
        """What the hooks report, judged once against the real reach of the caller.

        * Each hook item is ``complete`` only when the records its declared domain finds are all visible to the caller:
          the count with elevated rights equals the count the caller sees (a missing ACL, a record rule, the company
          fence and a visibility policy all show up as a difference).
        * An application model that links to a partner and no item covers is ``unhandled`` when it holds any record that
          references the party, whoever can see it (its ``count`` is what the caller sees), and ``empty`` (listed by model) when it holds none.
        * A party shared across the tenant (no company) can be referenced from any company, so the caller's session must
          cover the root and every branch of the tenant; a party of one company needs that company. Otherwise every item
          of an application is incomplete (``session_does_not_cover_every_company``).
        * A sealed model (``_liwan_subject_sealed``) is in none of these lists. ``kept_by_law`` holds one fixed key while
          any model is sealed, whoever the customer is, so the plan never tells whether this one has such records.
        """
        coverage = self.env[HOOKS]._liwan_subject_coverage()
        sealed = self._liwan_sealed(coverage)
        hook_items = self._liwan_unique(self.env[HOOKS]._liwan_subject_erase_preview(partners), 'preview item')
        items = []
        covered_domains = {}
        for item in hook_items:
            if set(item) != HOOK_ITEM_KEYS:
                self._liwan_hook_error(item.get('key'), 'an item has the keys %s' % sorted(HOOK_ITEM_KEYS))
            if item['key'] not in coverage:
                self._liwan_hook_error(item['key'], 'an item has no declared coverage')
            model, builder = coverage[item['key']]
            domain = builder(partners)
            covered_domains.setdefault(model, []).append(domain)
            complete = self._liwan_visible_count(model, domain) == self._liwan_elevated_count(model, domain)
            items.append({**item, 'complete': complete})
        unhandled, empty = self._liwan_uncovered(partners, covered_domains, sealed)
        items = self._liwan_unique([*items, *unhandled], 'preview item')
        covers_all = self._liwan_covers_all(customer)
        incomplete = []
        for item in items:
            if item['action'] == ACTION_UNHANDLED:
                reason = 'application_has_no_hook'
            elif not covers_all and item['owner'] != CORE_OWNER:
                item = {**item, 'complete': False}
                reason = 'session_does_not_cover_every_company'
            elif not item['complete']:
                reason = 'caller_cannot_reach_all_records'
            else:
                continue
            incomplete.append({'key': item['key'], 'owner': item['owner'], 'reason': reason})
        return {
            'items': items, 'incomplete': incomplete, 'empty': empty,
            'kept_by_law': [RECORDS_KEPT_BY_LAW] if sealed else [],
            'reach': {'shared': not customer.company_id, 'covers_all': covers_all},
        }

    @api.model
    def _liwan_sealed(self, coverage):
        """The names of the sealed models. A declaration that could hide data an erase must reach raises: a model that
        does not exist, a stock one (its records are ordinary customer data on some tenant), one with no stored link to a
        partner, one on the no-data list and one that a coverage item also names. So does a model that would lose what it
        must keep, because it delegates to the partner an erase clears or stores a value the ORM copies from it."""
        sealed = self.env[HOOKS]._liwan_subject_sealed()
        covered = {model for model, _builder in coverage.values()}
        for name in sealed:
            if name not in self.env.registry:
                self._liwan_hook_error(name, 'a sealed model does not exist')
            if not self._liwan_model_owner(name).startswith(OWNER_MODULE_PREFIXES):
                self._liwan_hook_error(name, 'a stock model cannot be sealed')
            links = self._liwan_partner_links(name)
            if not links:
                self._liwan_hook_error(name, 'a sealed model is a concrete model with a stored link to a partner')
            if self._liwan_holds_no_customer_data(name):
                self._liwan_hook_error(name, 'a model on the no-data list cannot be sealed')
            if name in covered:
                self._liwan_hook_error(name, 'a sealed model has a declared coverage')
            if 'res.partner' in self.env[name]._inherits:
                self._liwan_hook_error(name, 'a sealed model stores its own fields and does not delegate to the partner')
            for field in self.env[name]._fields.values():
                if field.store and field.related and field.related.split('.')[0] in links:
                    self._liwan_hook_error(name, f'a sealed model stores its own copy of {field.name}, not a related one')
        return frozenset(sealed)

    @api.model
    def _liwan_model_owner(self, model_name):
        """The addon that defines the model, whichever addons extend it."""
        return getattr(self.env.registry[model_name], '_original_module', None) or ''

    @api.model
    def _liwan_holds_no_customer_data(self, model_name):
        return model_name in NO_CUSTOMER_DATA or model_name.startswith(NO_CUSTOMER_DATA_PREFIXES)

    @api.model
    def _liwan_partner_links(self, model_name):
        """The stored fields of a concrete model that link to a partner; none for an abstract or transient model or a
        database view."""
        model = self.env[model_name]
        if model._abstract or model._transient or not model._auto:
            return []
        return [
            field.name for field in model._fields.values()
            if field.store and field.type in ('many2one', 'many2many') and field.comodel_name == 'res.partner'
        ]

    @api.model
    def _liwan_covers_all(self, customer):
        """Whether the caller's allowed companies hold every company that can have records about the party: its own, or
        for a shared party the tenant root and every active branch (``liwan.entitlement.service._liwan_branches``)."""
        if customer.company_id:
            required = customer.company_id
        else:
            service = self.env['liwan.entitlement.service']
            required = service._liwan_profile().root_company_id | service._liwan_branches().company_id
        return required <= self.env.companies

    @api.model
    def _liwan_visible_count(self, model_name, domain):
        """How many records of ``model_name`` the domain finds as the caller: a missing ACL means none are visible."""
        try:
            return self.env[model_name].with_context(active_test=False).search_count(domain)
        except AccessError:
            return 0

    @api.model
    def _liwan_elevated_count(self, model_name, domain):
        """How many records of ``model_name`` the domain finds whatever the caller may see. It only ever decides a
        boolean (``complete`` and whether an uncovered model holds a record): the number itself never reaches the
        preview, the export or the log, so a record the caller cannot reach is neither counted nor disclosed to them."""
        return self.env[model_name].sudo().with_context(active_test=False).search_count(domain)

    @api.model
    def _liwan_uncovered(self, partners, covered_domains, sealed):
        """``(items, empty)``: partner-linked models not on the no-data list that hold records outside every hook's
        declared coverage (counted with elevated rights), plus uncovered models with no records about the party.

        A model partially covered by a hook (e.g. booking-only ``calendar.event`` rows) is still checked for any
        partner-linked record outside the union of its declared coverage domains, so non-covered rows are reported
        ``unhandled`` instead of silently passing erasure. A sealed model is skipped before any count.
        """
        items, empty = [], []
        for name in sorted(self.env.registry):
            if name in sealed or self._liwan_holds_no_customer_data(name):
                continue
            links = self._liwan_partner_links(name)
            if not links:
                continue
            partner_domain = Domain.OR(Domain(link, 'in', partners.ids) for link in links)
            total = self._liwan_elevated_count(name, partner_domain)
            if name in covered_domains:
                if not total:
                    continue
                covered_union = Domain.OR(Domain(dom) for dom in covered_domains[name])
                covered_linked = self._liwan_elevated_count(name, partner_domain & covered_union)
                if total > covered_linked:
                    visible_total = self._liwan_visible_count(name, partner_domain)
                    visible_covered = self._liwan_visible_count(name, partner_domain & covered_union)
                    items.append({
                        'key': name, 'owner': self._liwan_model_owner(name),
                        'action': ACTION_UNHANDLED, 'count': max(0, visible_total - visible_covered), 'complete': False,
                    })
            elif total:
                items.append({
                    'key': name, 'owner': self._liwan_model_owner(name), 'action': ACTION_UNHANDLED,
                    'count': self._liwan_visible_count(name, partner_domain), 'complete': False,
                })
            else:
                empty.append(name)
        return items, empty

    @api.model
    def _liwan_erase(self, customer_id, token, confirmation, reason, received_on=None):
        """Anonymise the customer, its child contacts and what every application holds about them, in this transaction.

        Needs the token of a preview of this customer taken by this caller in this company, not older than ten minutes
        and with the customer unchanged since; the token is deleted by its use, so it works once. ``confirmation`` is the customer's name as the
        caller sees it. ``received_on`` is the date the customer's request was received, today (``_liwan_request_day``) when it is not
        given and never a later day. An already erased customer is a no-op: ``(None, {})``, nothing is recorded.
        """
        customer, partners = self._liwan_subject(customer_id)
        self._liwan_lock(customer)
        self._liwan_consume_token(customer, token)
        if confirmation != customer.name:
            code = 'invalid'
            raise LiwanAccessRule(code, 'the confirmation is not the name of the customer', field='confirmation', status=422)
        today = self._liwan_request_day(customer)
        received_on = received_on or today
        if received_on > today:
            code = 'invalid'
            raise LiwanAccessRule(code, 'the request cannot be received after today', field='received_on', status=422)
        if self._liwan_is_erased(customer):
            return None, {}
        plan = self._liwan_plan(customer, partners)
        incomplete = plan['incomplete']
        if incomplete:
            # An erase never reports success while data it knows about is left: nothing is written or logged.
            code = 'erase_incomplete'
            raise LiwanAccessRule(
                code, 'the caller cannot reach every record to erase', status=409, details={'incomplete': incomplete},
            )
        counts = self.env[HOOKS]._liwan_subject_erase(partners)
        retained = [item['key'] for item in plan['items'] if item['action'] == ACTION_RETAIN and item['count']]
        return self._liwan_log(
            customer, KIND_ERASE, reason, counts, received_on, [*retained, *plan['kept_by_law']],
        ), counts

    # ---- export ----

    @api.model
    def _liwan_export(self, customer_id, reason):
        """``(content, filename, request)``: one .xlsx with a sheet per contributing application, and the logged request."""
        customer, partners = self._liwan_subject(customer_id)
        sheets = self._liwan_unique(self.env[HOOKS]._liwan_subject_export(partners), 'export sheet')
        for sheet in sheets:
            if set(sheet) != SHEET_KEYS:
                self._liwan_hook_error(sheet.get('key'), 'an export sheet has the keys %s' % sorted(SHEET_KEYS))
        counts = {sheet['key']: len(sheet['rows']) for sheet in sheets}
        files = [Sheet(sheet['title'], sheet['header'], sheet['rows']) for sheet in sheets]
        plan = self._liwan_plan(customer, partners)
        not_included = [[item['key'], item['owner'], item['reason']] for item in plan['incomplete']]
        not_included += [[key, CORE_OWNER, key] for key in plan['kept_by_law']]
        if not_included:
            # What could not be included is listed first, so the file never looks complete when it is not.
            files.insert(0, Sheet(NOT_INCLUDED_SHEET, ['key', 'owner', 'reason'], not_included))
            counts['incomplete'] = [key for key, _owner, _reason in not_included]
        content = xlsx_bytes(files, right_to_left=True)
        today = self._liwan_request_day(customer)
        request = self._liwan_log(customer, KIND_EXPORT, reason, counts, today)
        return content, f'customer-{customer.id}-{today}.xlsx', request

    # ---- token, lock, log ----

    @api.model
    def _liwan_token(self, customer):
        return self.env['liwan.customers.privacy.token']._liwan_issue(customer, TOKEN_TTL)

    @api.model
    def _liwan_consume_token(self, customer, token):
        """Delete the token of a preview of ``customer`` by this caller in this company, or 422 ``invalid_token``.

        The row is the caller's own (a record rule), so another caller's token is simply not found.
        """
        row = self.env['liwan.customers.privacy.token'].search([('token_hash', '=', token_hash(token))], limit=1)
        if not row:
            _refuse_token('the token is not valid: preview the erase again')
        if row.expires < fields.Datetime.now():
            _refuse_token('the token has expired: preview the erase again')
        if (row.partner_id, row.company_id, row.written) != (
            customer.id, self.env.company, fields.Datetime.to_string(customer.write_date),
        ):
            _refuse_token('the token is for another customer or state: preview the erase again')
        row.unlink()

    @api.model
    def _liwan_lock(self, customer):
        """Hold the customer's row, so two erases with one token cannot both pass the token's state check."""
        try:
            customer.lock_for_update()
        except LockError:
            code = 'conflict'
            raise LiwanAccessRule(code, 'another request on this customer is running', status=409) from None
        customer.invalidate_recordset(['write_date'])

    @api.model
    def _liwan_log_company(self, customer):
        """The company the log of a request belongs to: the party's own, and for a shared party the tenant root."""
        return customer.company_id or self.env['liwan.entitlement.service']._liwan_profile().root_company_id

    @api.model
    def _liwan_request_day(self, customer):
        """Today for a request about ``customer``: the day of the company that logs it, because that company has to answer
        it in time, whoever handles it."""
        return self.env['liwan.entitlement.service']._liwan_company_today(self._liwan_log_company(customer))

    @api.model
    def _liwan_log(self, customer, kind, reason, counts, received_on, retained=()):
        return self.env['liwan.customers.privacy.request'].create({
            'partner_id': customer.id, 'kind': kind, 'reason': reason, 'counts': counts,
            'company_id': self._liwan_log_company(customer).id, 'received_on': received_on, 'retained': list(retained),
        })

    @api.model
    def _liwan_unique(self, entries, label):
        keys = [entry['key'] for entry in entries]
        if len(set(keys)) != len(keys):
            self._liwan_hook_error(next(key for key in keys if keys.count(key) > 1), f'duplicate {label}')
        return entries

    @api.model
    def _liwan_hook_error(self, key, message):
        msg = f'liwan_customers: privacy hook {key!r}: {message}'
        raise ValueError(msg)
