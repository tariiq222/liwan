# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .constants import (
    SITE_COMPONENT_MODEL,
    SITE_MODEL,
    SITE_VISITOR_LIMIT_DEFAULT,
    SITE_VISITOR_LIMIT_MAX,
)


class LiwanIntegrationSite(models.Model):
    """One website of a company, built and hosted outside LiwanOS (spec 2027-01-01, section 5.1).

    The site is the bound record of its one publishable key, and the rows of ``component_ids`` are the only source of what
    that key may do: switching a component never touches the key. ``active`` is the only switch of the whole site. An
    application adds the settings of its component to the site through ``_inherit`` and describes them in the registry
    (``_liwan_site_component_definitions``).
    """
    _name = SITE_MODEL
    _description = 'LiwanOS connected website'
    _liwan_scope = 'company'
    _order = 'id desc'

    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True, ondelete='cascade',
    )
    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    # The connection that checks the visitors of the site's write routes.
    human_check_connection_id = fields.Many2one(
        'liwan.integration.connection', index='btree_not_null', ondelete='restrict',
    )
    # The writes one visitor may send in a minute; the site's own limit is its key's.
    visitor_limit_per_minute = fields.Integer(required=True, default=SITE_VISITOR_LIMIT_DEFAULT)
    component_ids = fields.One2many(SITE_COMPONENT_MODEL, 'site_id')
    # Optimistic concurrency of the settings routes, which compare and raise it.
    revision = fields.Integer(required=True, default=1, copy=False)

    _visitor_limit_range = models.Constraint(
        f'CHECK(visitor_limit_per_minute BETWEEN 1 AND {SITE_VISITOR_LIMIT_MAX})',
        f'The visitor limit is 1 to {SITE_VISITOR_LIMIT_MAX} requests a minute.',
    )
    _revision_positive = models.Constraint('CHECK(revision > 0)', 'a saved revision must be positive')

    @api.constrains('human_check_connection_id', 'company_id')
    def _check_human_check_connection(self):
        for site in self:
            connection = site.human_check_connection_id
            if not connection:
                continue
            if connection.company_id != site.company_id:
                raise ValidationError(self.env._('The human check connection must be one of the site\'s company.'))
            if 'human_check' not in connection._liwan_definition()['capabilities']:
                raise ValidationError(self.env._('The connection does not offer a human check.'))

    def write(self, vals):
        if 'company_id' in vals:
            raise UserError(self.env._('The company of a site is fixed at create.'))
        result = super().write(vals)
        if 'name' in vals:
            # The key is named after its site, in the lists and in the audit trail.
            for site in self:
                for key in site._liwan_key():
                    key._liwan_update({'name': site.name})
        return result

    def unlink(self):
        """A site takes its key with it; the audit trail of the key stays."""
        for site in self:
            for key in site._liwan_key():
                key._liwan_delete()
        return super().unlink()

    @api.model
    def _liwan_create_site(self, values, *, allowed_origins, rate_limit_per_minute):
        """Create a site of the current company and its key; ``(site, value)``. The key's value is shown once."""
        site = self.create({**values, 'company_id': self.env.company.id})
        _key, value = self.env['liwan.integration.key']._liwan_create_key({
            'name': site.name, 'kind': 'publishable', 'bound_model': SITE_MODEL, 'bound_res_id': site.id,
            'allowed_origins': allowed_origins, 'rate_limit_per_minute': rate_limit_per_minute,
        })
        return site, value

    def _liwan_key(self):
        """The site's one publishable key."""
        self.ensure_one()
        return self.env['liwan.integration.key'].with_context(active_test=False).search(
            [('bound_model', '=', SITE_MODEL), ('bound_res_id', '=', self.id)], limit=1,
        )

    def _liwan_rotate_key(self):
        """Replace the key's value at once (the site stops until it is given the new one) and return the new value."""
        return self._liwan_key()._liwan_rotate()

    def _liwan_enabled_components(self):
        """The keys of the registered components that are switched on for the site, in registration order."""
        self.ensure_one()
        enabled = set(self.component_ids.mapped('component'))
        return tuple(key for key in self.env['liwan.integration.registry']._liwan_site_component_map() if key in enabled)

    def _liwan_set_component(self, key, enabled, values):
        """Switch the component ``key`` on or off and write ``values`` (ORM write values) into the fields it declares.

        Switching a component off keeps its field values, so switching it on again resumes what was set.
        """
        self.ensure_one()
        definition = self.env['liwan.integration.registry']._liwan_site_component_map().get(key)
        if not definition:
            raise ValidationError(self.env._('The component %(key)s is not registered.', key=key))
        unknown = sorted(set(values or ()) - {field['name'] for field in definition['fields']})
        if unknown:
            raise ValidationError(self.env._('The component %(key)s has no field %(name)s.', key=key, name=unknown[0]))
        if values:
            self.write(values)
        row = self.component_ids.filtered(lambda component: component.component == key)
        if enabled and not row:
            self.env[SITE_COMPONENT_MODEL].create({'site_id': self.id, 'component': key})
        elif not enabled:
            row.unlink()


class LiwanIntegrationSiteComponent(models.Model):
    """A component that is switched on for a site: the row is the switch, and the auth method reads it on every request."""
    _name = SITE_COMPONENT_MODEL
    _description = 'LiwanOS enabled website component'
    _liwan_scope = 'company'

    site_id = fields.Many2one(SITE_MODEL, required=True, ondelete='cascade')
    component = fields.Selection('_liwan_component_selection', required=True)
    company_id = fields.Many2one(related='site_id.company_id', store=True, index=True)

    _site_component_unique = models.Constraint('UNIQUE(site_id, component)', 'A site has a component once.')

    @api.model
    def _liwan_component_selection(self):
        components = self.env['liwan.integration.registry']._liwan_site_component_map()
        return [(key, item['label']) for key, item in components.items()]
