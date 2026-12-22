# Part of Odoo. See LICENSE file for full copyright and licensing details.
import secrets

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .constants import (
    ENDPOINT_SECRET_BYTES,
    ENDPOINT_SECRET_PREFIX,
    ENDPOINT_STATES,
    SECRET_OVERLAP,
    SECRET_PURPOSE,
)
from .webhook_sender import AddressRefused
from odoo.addons.liwan_core.models import secret_box

# The company is fixed at create (spec section 5): the endpoint receives only that company's events.
FIXED_FIELDS = frozenset({'company_id'})


def new_secret():
    """A fresh endpoint secret: ``whsec_`` plus 32 random bytes in base64url (43 characters)."""
    return ENDPOINT_SECRET_PREFIX + secrets.token_urlsafe(ENDPOINT_SECRET_BYTES)


class LiwanIntegrationEndpoint(models.Model):
    """An address of one company that receives its signed events (spec section 5).

    There is no ``active`` field on purpose: Odoo hides a record whose ``active`` is false from every search, and an
    endpoint that is not active must stay listed. The wire flag ``active`` is ``state == 'active'``. The secret is
    sealed (``secret_box``, purpose ``liwan_integrations``); it leaves the server once, in the answer of
    ``_liwan_create_endpoint`` and ``_liwan_rotate``.
    """
    _name = 'liwan.integration.endpoint'
    _inherit = 'liwan.sealed.mixin'
    _description = 'LiwanOS outbound event endpoint'
    _liwan_sealed_fields = {'secret_current_enc': SECRET_PURPOSE, 'secret_previous_enc': SECRET_PURPOSE}
    _liwan_scope = 'company'
    _order = 'id desc'

    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True, ondelete='cascade',
    )
    name = fields.Char(required=True)
    url = fields.Char(required=True)
    # The registered event types the endpoint receives, a list of distinct type names.
    event_types = fields.Json(required=True, copy=False)
    state = fields.Selection(ENDPOINT_STATES, required=True, default='active', index=True)
    consecutive_failures = fields.Integer(required=True, default=0)
    last_success_at = fields.Datetime(copy=False)
    disabled_at = fields.Datetime(copy=False)
    secret_current_enc = fields.Char(required=True, copy=False)
    secret_previous_enc = fields.Char(copy=False)
    previous_valid_until = fields.Datetime(copy=False)
    dispatch_ids = fields.One2many('liwan.integration.dispatch', 'endpoint_id')

    _failures_not_negative = models.Constraint('CHECK(consecutive_failures >= 0)', 'The failure count cannot be negative.')

    # --- rules ---

    @api.constrains('url')
    def _check_url(self):
        for endpoint in self:
            self._liwan_check_url(endpoint.url)

    @api.constrains('event_types')
    def _check_event_types(self):
        registered = self.env['liwan.integration.registry']._liwan_event_type_map()
        for endpoint in self:
            types = endpoint.event_types
            valid = (
                isinstance(types, list) and types and len(set(map(str, types))) == len(types)
                and all(isinstance(item, str) and item in registered for item in types)
            )
            if not valid:
                raise ValidationError(self.env._('An endpoint receives a list of one or more distinct registered event types.'))

    @api.constrains('name')
    def _check_name(self):
        for endpoint in self:
            if not endpoint.name or not endpoint.name.strip():
                raise ValidationError(self.env._('An endpoint has a name.'))

    @api.model
    def _liwan_check_url(self, url):
        """``ValidationError`` unless ``url`` is an allowed endpoint URL now (https, no private target; spec section 5)."""
        try:
            self.env['liwan.integration.webhook']._liwan_validate_url(url)
        except AddressRefused as refused:
            raise ValidationError(self.env._('The URL is refused: %(reason)s.', reason=refused.reason)) from None

    @api.model
    def _liwan_check_subscribable(self, event_types):
        """A non-empty list of registered event types whose owning feature is open for the tenant."""
        if not isinstance(event_types, list) or not event_types:
            raise ValidationError(self.env._('An endpoint receives one or more event types.'))
        offered = {item['type'] for item in self.env['liwan.integration.registry']._liwan_open_event_types()}
        unknown = [item for item in event_types if not isinstance(item, str) or item not in offered]
        if unknown:
            raise ValidationError(self.env._('The event type %(type)s is not available.', type=unknown[0]))

    # --- writes of the settings routes ---

    def write(self, vals):
        if FIXED_FIELDS & set(vals):
            raise UserError(self.env._('The company of an endpoint is fixed at create.'))
        return super().write(vals)

    @api.model
    def _liwan_create_endpoint(self, values):
        """Create an endpoint of the current company from ``name``, ``url`` and ``event_types``; ``(endpoint, secret)``.

        The secret is shown once.
        """
        self._liwan_check_subscribable(values['event_types'])
        secret = new_secret()
        endpoint = self.create({
            'name': values['name'], 'url': values['url'], 'event_types': values['event_types'],
            'company_id': self.env.company.id, 'secret_current_enc': secret_box.encrypt(self.env, SECRET_PURPOSE, secret),
        })
        return endpoint, secret

    def _liwan_update(self, values):
        """Write ``name``, ``url``, ``event_types`` and ``active``: true re-enables, false sets ``disabled``."""
        self.ensure_one()
        changes = {name: values[name] for name in ('name', 'url', 'event_types') if name in values}
        if 'event_types' in changes:
            self._liwan_check_subscribable(changes['event_types'])
        if changes:
            self.write(changes)
        if 'active' in values:
            if values['active']:
                if self.state != 'active':
                    self._liwan_set_state('active')
            elif self.state != 'disabled':
                self._liwan_set_state('disabled')

    def _liwan_set_state(self, state):
        """Move to ``state``. Leaving ``active`` cancels the pending dispatches; re-enabling replays nothing."""
        self.ensure_one()
        if state == 'active':
            self.write({'state': 'active', 'consecutive_failures': 0, 'disabled_at': False})
            return
        values = {'state': state}
        if self.state == 'active':
            values['disabled_at'] = fields.Datetime.now()
        self.write(values)
        self._liwan_cancel_pending()

    def _liwan_cancel_pending(self):
        self.ensure_one()
        self.dispatch_ids.filtered(lambda dispatch: dispatch.state == 'pending').write(
            {'state': 'cancelled', 'next_attempt_at': False},
        )

    def _liwan_rotate(self):
        """Sign with a new secret from now on, return it once, and keep the old one signing a second ``v1`` for 24 hours.

        A rotation inside a running overlap drops the oldest secret at once, so an endpoint never has more than two.
        """
        self.ensure_one()
        secret = new_secret()
        self.write({
            'secret_previous_enc': self.secret_current_enc,
            'previous_valid_until': fields.Datetime.now() + SECRET_OVERLAP,
            'secret_current_enc': secret_box.encrypt(self.env, SECRET_PURPOSE, secret),
        })
        return secret

    def _liwan_delete(self):
        self.ensure_one()
        self.unlink()

    # --- signing ---

    def _liwan_signing_secrets(self, now=None):
        """The secrets that sign an attempt, the newest first: the current one and, during the overlap, the previous one."""
        self.ensure_one()
        now = now or fields.Datetime.now()
        sealed = [self.secret_current_enc]
        if self.secret_previous_enc and self.previous_valid_until and now < self.previous_valid_until:
            sealed.append(self.secret_previous_enc)
        return [secret_box.decrypt(self.env, SECRET_PURPOSE, token) for token in sealed]

    @api.model
    def _liwan_clear_expired_previous(self):
        """Forget the previous secrets whose overlap is over (daily cron, root user)."""
        expired = self.search([('secret_previous_enc', '!=', False), ('previous_valid_until', '<=', fields.Datetime.now())])
        expired.write({'secret_previous_enc': False, 'previous_valid_until': False})

    # --- the bell notice ---

    def _liwan_notify_endpoint_disabled(self):
        """Hook: this endpoint was just moved to ``disabled_failing``; tell the users who hold ``integrations.manage``.

        The service sends no notice itself and imports no notification addon; a bridge extends this method.
        """
        self.ensure_one()
