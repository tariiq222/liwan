# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import api, models
from odoo.exceptions import ValidationError

from .constants import SITE_MODEL

COMPONENT_KEY = re.compile(r'[a-z][a-z_]*\.[a-z][a-z_]*')
COMPONENT_TEXTS = ('owner', 'manage_capability', 'label')
# The declared field types (`IntegrationSiteFieldTypeSchema`) and the Odoo field types each one may name.
FIELD_TYPES = {
    'boolean': ('boolean',),
    'integer': ('integer',),
    'selection': ('selection',),
    'text': ('char', 'text'),
    'relation': ('many2one',),
    'relations': ('many2many',),
    'rows': ('one2many',),
}
COLUMN_TYPES = FIELD_TYPES.keys() - {'relations', 'rows'}


def _is_text(value):
    return isinstance(value, str) and bool(value)


class LiwanIntegrationSiteRegistry(models.AbstractModel):
    """The components a website may have switched on, registered by the applications that own their routes.

    The service defines no component and names no application. A component lists the key scopes its routes need; the
    enabled components of a site are the only source of what the site's key may do.
    """
    _inherit = 'liwan.integration.registry'

    @api.model
    def _liwan_site_component_definitions(self):
        """Pure descriptors, added by the owning application through ``super()``::

            {'key': 'desk.ticket_form', 'owner': 'liwan_desk', 'scopes': ('desk.tickets.create',),
             'manage_capability': 'desk.settings.manage', 'label': 'integrations.sites.component.desk.ticket_form.label',
             'fields': ({'name': 'desk_team_id', 'type': 'relation', 'label': '...', 'required': True},)}

        ``manage_capability`` is the owner's capability that changing the component needs besides ``integrations.manage``;
        each ``label`` is a locale key under ``integrations.sites.component.<component key>``, in the one namespace the
        website pages of the web load. ``fields`` names the fields the owner adds to ``liwan.integration.site`` through
        ``_inherit``, each of a type of ``FIELD_TYPES``; a ``rows`` field also names its ``columns`` (the same shape) on the
        model of its rows.
        """
        return ()

    @api.model
    def _liwan_site_component_options(self, component_key, path):
        """``[{'id', 'name'}]`` of what one field of a component may be set to, in the caller's environment.

        ``path`` is the field's name, or ``<field>.<column>`` for a column of a ``rows`` field. A selection offers its own
        values; the owning application answers for its relations through ``super()``.
        """
        field = self._liwan_site_component_field(component_key, path)
        if field is None or field.type != 'selection':
            return []
        return [{'id': value, 'name': name} for value, name in field._description_selection(self.env)]

    @api.model
    def _liwan_site_component_field(self, component_key, path):
        """The Odoo field that a declared ``path`` of a component names, or None when the component declares no such path."""
        definition = self._liwan_site_component_map().get(component_key)
        name, _dot, column = path.partition('.')
        declared = next((item for item in definition['fields'] if item['name'] == name), None) if definition else None
        if declared is None:
            return None
        field = self.env[SITE_MODEL]._fields[name]
        if not column:
            return field
        if all(item['name'] != column for item in declared.get('columns', ())):
            return None
        return self.env[field.comodel_name]._fields[column]

    @api.model
    def _liwan_site_component_map(self):
        """``{key: definition}`` of the registered components, in registration order, each one checked."""
        scope_map = self._liwan_key_scope_map()
        components, scope_owners = {}, {}
        for item in self._liwan_site_component_definitions():
            key = item.get('key')
            if not _is_text(key) or not COMPONENT_KEY.fullmatch(key) or key in components:
                raise ValidationError(self.env._('liwan_integrations: a site component is invalid or duplicated: %(key)s', key=key))
            missing = [name for name in COMPONENT_TEXTS if not _is_text(item.get(name))]
            if missing:
                raise ValidationError(self.env._(
                    'liwan_integrations: site component %(key)s has no %(name)s', key=key, name=missing[0],
                ))
            self._liwan_check_component_scopes(item, scope_map, scope_owners)
            if not isinstance(item.get('fields'), tuple):
                raise ValidationError(self.env._('liwan_integrations: site component %(key)s needs a tuple of fields', key=key))
            for field in item['fields']:
                self._liwan_check_component_field(key, field, SITE_MODEL, FIELD_TYPES.keys())
            components[key] = item
        return components

    @api.model
    def _liwan_check_component_scopes(self, item, scope_map, scope_owners):
        """Each scope is a registered browser-safe one that no other component lists (``scope_owners`` is filled here)."""
        key, scopes = item['key'], item.get('scopes')
        if not isinstance(scopes, tuple) or not scopes:
            raise ValidationError(self.env._('liwan_integrations: site component %(key)s needs a tuple of scopes', key=key))
        for scope in scopes:
            if scope not in scope_map or not scope_map[scope]['browser_safe']:
                raise ValidationError(self.env._(
                    'liwan_integrations: site component %(key)s lists %(scope)s, which is not a registered browser-safe scope',
                    key=key, scope=scope,
                ))
            if scope in scope_owners:
                raise ValidationError(self.env._(
                    'liwan_integrations: the scope %(scope)s is listed by the site components %(first)s and %(second)s',
                    scope=scope, first=scope_owners[scope], second=key,
                ))
            scope_owners[scope] = key

    @api.model
    def _liwan_check_component_field(self, key, field, model, types):
        """A declared field, or a column of a ``rows`` field, is a real field of ``model`` that fits its declared type."""
        name, kind = field.get('name'), field.get('type')
        real = self.env[model]._fields.get(name)
        if real is None or kind not in types or real.type not in FIELD_TYPES[kind]:
            raise ValidationError(self.env._(
                'liwan_integrations: site component %(key)s declares %(name)s as %(type)s, which %(model)s does not have',
                key=key, name=name, type=kind, model=model,
            ))
        if not _is_text(field.get('label')) or not isinstance(field.get('required'), bool):
            raise ValidationError(self.env._(
                'liwan_integrations: the field %(name)s of site component %(key)s needs a label and a boolean required',
                key=key, name=name,
            ))
        columns = field.get('columns')
        if kind != 'rows':
            valid = columns is None
        else:
            valid = isinstance(columns, tuple) and bool(columns)
        if not valid:
            raise ValidationError(self.env._(
                'liwan_integrations: the field %(name)s of site component %(key)s names columns exactly when it is rows',
                key=key, name=name,
            ))
        for column in columns or ():
            self._liwan_check_component_field(key, column, real.comodel_name, COLUMN_TYPES)

    @api.model
    def _liwan_site_scope_components(self, scope):
        """The keys of the components that list ``scope``: a site key holds the scope while one of them is enabled."""
        return tuple(key for key, item in self._liwan_site_component_map().items() if scope in item['scopes'])
