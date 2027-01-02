# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib
import re
import secrets

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .constants import (
    BUDGET_REQUESTS,
    INTEGRATION_USER,
    KEY_KINDS,
    KEY_ORIGINS_MAX,
    KEY_PREFIX_LENGTH,
    KEY_PREFIXES,
    KEY_RANDOM_BYTES,
    KEY_RATE_LIMIT_DEFAULT,
    KEY_RATE_LIMIT_MAX,
    SITE_MODEL,
)
from .errors import IntegrationRefused
from .integration_key_usage import (
    charge_key,
    count_visitor,
    counter_transaction,
    mark_used,
)
from odoo.addons.liwan_api.models.client_address import client_bucket

SECONDS_PER_MINUTE = 60
# `IntegrationKeyOriginSchema`: `https://host[:port]`, lowercase host, no path, no wildcard, no trailing slash.
ORIGIN = re.compile(r'https://[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::\d{1,5})?')
# Company, kind, scopes, binding and customer are fixed at create (spec section 8). What a website's key may do changes with
# the components of its site, never on the key.
FIXED_FIELDS = frozenset({'company_id', 'kind', 'scopes', 'bound_model', 'bound_res_id', 'customer_id'})
AUDIT_ACTIONS = [
    ('create', 'Created'), ('update', 'Updated'), ('rotate', 'Rotated'),
    ('disable', 'Disabled'), ('enable', 'Enabled'), ('delete', 'Deleted'),
]


def hash_value(value):
    """The stored form of a key value: the SHA-256 hex of the full value, kind prefix included."""
    return hashlib.sha256(value.encode()).hexdigest()


def new_value(kind):
    """``(value, prefix)`` of a fresh key of ``kind``: the kind prefix and 32 random bytes in base64url."""
    token = secrets.token_urlsafe(KEY_RANDOM_BYTES)
    return KEY_PREFIXES[kind] + token, token[:KEY_PREFIX_LENGTH]


def binding_probe(env, model, res_id, company_id):
    """The record ``res_id`` of ``model`` exists in company ``company_id`` and is not archived.

    One ``search`` of at most one row by id on every call, with the company and the active filter when the model has
    them: the auth method runs it on every path (against the key model itself when no bound record is known), so a
    refused request does the same work as an accepted one.
    """
    Model = env[model]
    domain = [('id', '=', res_id)]
    if 'company_id' in Model._fields:
        domain.append(('company_id', '=', company_id))
    if 'active' in Model._fields:
        domain.append(('active', '=', True))
    return Model.search(domain, limit=1)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


class LiwanIntegrationKey(models.Model):
    """A machine credential of the ``integration_key`` auth method, owned by one company (spec section 8).

    Only the SHA-256 of the value is stored; the value itself is returned once, by ``_liwan_create_key`` and
    ``_liwan_rotate``. The session settings routes are the only writers; the technical user of the auth method
    only reads keys, and writes its usage into ``liwan.integration.key.usage`` and ``liwan.integration.key.bucket``.
    """
    _name = 'liwan.integration.key'
    _description = 'LiwanOS integration key'
    _liwan_scope = 'company'
    _order = 'id desc'

    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True, ondelete='cascade',
    )
    name = fields.Char(required=True)
    kind = fields.Selection(KEY_KINDS, required=True)
    value_hash = fields.Char(required=True, copy=False)
    prefix = fields.Char(required=True, copy=False)
    # The registered scope keys a secret key holds, in the order given at create; checked against the registry. Null on the
    # key of a website, whose enabled components say what it may do.
    scopes = fields.Json(copy=False)
    bound_model = fields.Char()
    bound_res_id = fields.Many2oneReference(model_field='bound_model')
    customer_id = fields.Many2one('res.partner', ondelete='restrict', index='btree_not_null')
    rate_limit_per_minute = fields.Integer(required=True, default=KEY_RATE_LIMIT_DEFAULT)
    # The exact origins a publishable key accepts; null on a secret key.
    allowed_origins = fields.Json(copy=False)
    active = fields.Boolean(default=True)
    rotated_at = fields.Datetime(copy=False)
    usage_ids = fields.One2many('liwan.integration.key.usage', 'key_id')
    last_used_at = fields.Datetime(compute='_compute_last_used_at')

    _value_hash_unique = models.Constraint('UNIQUE(value_hash)', 'An integration key value must be unique.')
    _rate_limit_range = models.Constraint(
        f'CHECK(rate_limit_per_minute BETWEEN 1 AND {KEY_RATE_LIMIT_MAX})',
        f'The rate limit is 1 to {KEY_RATE_LIMIT_MAX} requests a minute.',
    )
    _scopes_null_for_a_site = models.Constraint(
        f"CHECK((scopes IS NULL) = (COALESCE(bound_model, '') = '{SITE_MODEL}'))",
        'A key holds scopes of its own exactly when it is not the key of a website.',
    )
    _site_unique = models.UniqueIndex(f"(bound_res_id) WHERE bound_model = '{SITE_MODEL}'", 'A website has one key.')

    @api.depends('usage_ids.last_used_at')
    def _compute_last_used_at(self):
        for key in self:
            key.last_used_at = key.usage_ids[:1].last_used_at

    # --- rules (spec section 8, "Rules on kind and binding") ---

    @api.constrains('kind', 'scopes', 'bound_model', 'bound_res_id', 'customer_id', 'allowed_origins', 'company_id')
    def _check_key_rules(self):
        scope_map = self.env['liwan.integration.registry']._liwan_key_scope_map()
        for key in self:
            if key.kind == 'publishable':
                key._liwan_check_publishable()
                continue
            if key.allowed_origins:
                raise ValidationError(self.env._('A secret key has no allowed origins.'))
            definitions = key._liwan_checked_scopes(scope_map)
            key._liwan_check_binding(definitions)
            key._liwan_check_customer(definitions)

    def _liwan_checked_scopes(self, scope_map):
        scopes = self.scopes
        if not isinstance(scopes, list) or not scopes or len(set(map(str, scopes))) != len(scopes):
            raise ValidationError(self.env._('A key holds a list of one or more distinct scopes.'))
        unknown = [scope for scope in scopes if not isinstance(scope, str) or scope not in scope_map]
        if unknown:
            raise ValidationError(self.env._('The scope %(scope)s is not registered.', scope=unknown[0]))
        return [scope_map[scope] for scope in scopes]

    def _liwan_check_publishable(self):
        """A publishable key is the key of one website: bound to it, with origins, and with no scopes and no customer."""
        if self.scopes:
            raise ValidationError(self.env._('A publishable key holds no scopes of its own: its website\'s components give them.'))
        if self.bound_model != SITE_MODEL or not self.bound_res_id:
            raise ValidationError(self.env._('A publishable key is bound to a website.'))
        if self.customer_id:
            raise ValidationError(self.env._('Only a key whose scopes need a customer names one.'))
        self._liwan_check_bound_record(SITE_MODEL)
        origins = self.allowed_origins
        valid = (
            isinstance(origins, list) and 1 <= len(origins) <= KEY_ORIGINS_MAX
            and all(isinstance(origin, str) and ORIGIN.fullmatch(origin) for origin in origins)
        )
        if not valid:
            raise ValidationError(self.env._(
                'A publishable key needs 1 to %(maximum)s exact origins such as https://example.com.',
                maximum=KEY_ORIGINS_MAX,
            ))

    def _liwan_check_binding(self, definitions):
        models_needed = {definition['binding_model'] for definition in definitions if definition['binding_model']}
        if SITE_MODEL in models_needed or self.bound_model == SITE_MODEL:
            raise ValidationError(self.env._('Only a publishable key is bound to a website.'))
        if len(models_needed) > 1:
            raise ValidationError(self.env._('A key cannot hold scopes that need two different bindings.'))
        bound = bool(self.bound_model or self.bound_res_id)
        if not models_needed:
            if bound:
                raise ValidationError(self.env._('These scopes take no bound record.'))
            return
        model = next(iter(models_needed))
        if self.bound_model != model or not self.bound_res_id:
            raise ValidationError(self.env._('These scopes need a bound record of %(model)s.', model=model))
        self._liwan_check_bound_record(model)

    def _liwan_check_bound_record(self, model):
        record = self.env[model].browse(self.bound_res_id).exists()
        if not record or 'company_id' not in record._fields or record.company_id != self.company_id:
            raise ValidationError(self.env._('The bound record must be a record of the key\'s company.'))

    def _liwan_check_binding_offered(self):
        """The owner of every bound scope of a secret key offers the bound record.

        Run on create in the caller's environment, as the binding options are listed: a constraint runs elevated, where the
        owner's record rules would not narrow the options.
        """
        registry = self.env['liwan.integration.registry']
        scope_map = registry._liwan_key_scope_map()
        for scope in self.scopes or ():
            if not scope_map[scope]['binding_model']:
                continue
            if self.bound_res_id not in {option['id'] for option in registry._liwan_key_binding_options(scope)}:
                raise ValidationError(self.env._('The scope %(scope)s cannot be bound to this record.', scope=scope))

    def _liwan_check_customer(self, definitions):
        needs_customer = any(definition['needs_customer'] for definition in definitions)
        if needs_customer != bool(self.customer_id):
            message = (
                self.env._('A key holding these scopes names the customer its records belong to.') if needs_customer
                else self.env._('Only a key whose scopes need a customer names one.')
            )
            raise ValidationError(message)
        if self.customer_id and not self.env['liwan.integration.registry']._liwan_key_customer_allowed(self):
            raise ValidationError(self.env._(
                'The customer must be an active customer of the key\'s company or one shared by the companies.',
            ))

    # --- writes of the settings routes ---

    def write(self, vals):
        if FIXED_FIELDS & set(vals):
            raise UserError(self.env._('The company, kind, scopes, binding and customer of a key are fixed at create.'))
        return super().write(vals)

    @api.model
    def _liwan_create_key(self, values):
        """Create a key of the current company from ``values`` and return ``(key, value)``; the value is shown once."""
        value, prefix = new_value(values['kind'])
        key = self.create({
            **values, 'company_id': self.env.company.id, 'value_hash': hash_value(value), 'prefix': prefix,
        })
        key._liwan_check_binding_offered()
        key._liwan_audit('create')
        return key, value

    def _liwan_update(self, values):
        """Write the editable fields and record the change as an update, a disable or an enable."""
        self.ensure_one()
        was_active = self.active
        self.write(values)
        if 'active' in values and values['active'] != was_active:
            self._liwan_audit('enable' if values['active'] else 'disable')
        if set(values) - {'active'}:
            self._liwan_audit('update')

    def _liwan_rotate(self):
        """Replace the value at once (the old one stops immediately) and return the new one."""
        self.ensure_one()
        value, prefix = new_value(self.kind)
        self.write({'value_hash': hash_value(value), 'prefix': prefix, 'rotated_at': fields.Datetime.now()})
        self._liwan_audit('rotate')
        return value

    def _liwan_delete(self):
        self.ensure_one()
        self._liwan_audit('delete')
        self.unlink()

    def _liwan_audit(self, action):
        self.ensure_one()
        self.env['liwan.integration.key.audit'].create({
            'company_id': self.company_id.id, 'action': action, 'key_record_id': self.id, 'key_name': self.name,
        })

    # --- the Python API of the routes that consume keys (controllers/integration.py) ---

    def _liwan_require_bound(self, model, record):
        """The bound record ``record`` (an id or a record) of ``model``, or the single refusal.

        A record outside the key's binding, one that no longer exists, an archived one and one moved to another
        company all refuse alike.
        """
        self.ensure_one()
        record_id = record.id if isinstance(record, models.BaseModel) else record
        if model != self.bound_model or not _is_int(record_id) or record_id != self.bound_res_id:
            raise IntegrationRefused()
        bound = binding_probe(self.env, model, record_id, self.company_id.id)
        if not bound:
            raise IntegrationRefused()
        return bound

    def _liwan_customer(self):
        """The customer (``res.partner``) the key's records belong to, or an empty recordset."""
        self.ensure_one()
        return self.customer_id

    # --- usage and rate counters (models/integration_key_usage.py) ---

    @staticmethod
    def _liwan_wait(count, limit, now):
        """The whole seconds to wait when ``count`` is over ``limit``, else 0."""
        return 0 if count <= limit else SECONDS_PER_MINUTE - now.second

    def _liwan_charge_request(self, budget_name=BUDGET_REQUESTS, limit=None, now=None):
        """Count one request against the key's own ``limit`` of a budget (``rate_limit_per_minute`` when none is given);
        return the whole seconds to wait, or 0 when it may run.

        A website's write is charged by the guard of its route, only after the human check has passed
        (``site_write_guard`` of ``controllers/site_guard.py``).
        """
        self.ensure_one()
        now = now or fields.Datetime.now()
        limit = self.rate_limit_per_minute if limit is None else limit
        with counter_transaction(self.env, self) as cr:
            count = charge_key(cr, self, now, budget_name)
        return self._liwan_wait(count, limit, now)

    def _liwan_record_use(self, now, *, budget, charge, client_ip=None):
        """Write what an accepted request leaves, in one transaction of its own, after every check that may fail.

        Everything is counted in ``budget`` (a ``Budget``). With ``charge`` the key's own limit is charged, and the wait
        in seconds is not 0 when it is spent. The visitor at ``client_ip`` is counted too, and its ``VisitorCount``
        returned (None when there is no client address). The use is marked in the same transaction.
        Returns ``(wait, visitor)``.
        """
        self.ensure_one()
        bucket = client_bucket(client_ip) if client_ip else None
        with counter_transaction(self.env, self) as cr:
            wait = self._liwan_wait(charge_key(cr, self, now, budget.name), budget.key_limit, now) if charge else 0
            visitor = count_visitor(cr, self, now, bucket, budget) if bucket else None
            mark_used(cr, self, now)
        return wait, visitor

    # --- the technical user ---

    @api.model
    def _liwan_sync_machine_user_companies(self):
        """Make the technical user a member of every company, so a request can run in its key's company alone.

        Called on install and upgrade; ``res.company.create`` links each new company. Membership gives the user
        nothing by itself: its only authority is its group's ACL rows, and every record rule still applies.
        """
        user = self.env.ref(INTEGRATION_USER)
        user.write({'company_ids': [Command.set(self.env['res.company'].with_context(active_test=False).search([]).ids)]})


class LiwanIntegrationKeyAudit(models.Model):
    """The trail of the settings actions on integration keys. It never holds a value or a hash."""
    _name = 'liwan.integration.key.audit'
    _description = 'LiwanOS integration key audit'
    _liwan_scope = 'company'
    _order = 'id desc'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    actor_id = fields.Many2one('res.users', required=True, default=lambda self: self.env.user, ondelete='restrict')
    action = fields.Selection(AUDIT_ACTIONS, required=True)
    # The key's id is kept as a number: the trail outlives a deleted key.
    key_record_id = fields.Integer(required=True, index=True)
    key_name = fields.Char(required=True)
