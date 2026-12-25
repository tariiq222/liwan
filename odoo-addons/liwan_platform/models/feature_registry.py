# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import ValidationError

FEATURE_TYPES = ('boolean', 'limit')
# Fields that describe an application's modules: they mean nothing on a limit.
HIERARCHY_FIELDS = ('parent', 'requires', 'presets')


class LiwanFeatureRegistry(models.AbstractModel):
    _name = 'liwan.feature.registry'
    _description = 'LiwanOS feature and module registry'
    _liwan_scope = 'global'

    @api.model
    def _liwan_feature_definitions(self):
        """Pure descriptors composed through super(); never a process-global set."""
        return (
            {
                'key': 'users.limit',
                'type': 'limit',
                'owner': 'liwan_platform',
                'module': 'liwan_platform',
            },
            {
                'key': 'storage.limit_mb',
                'type': 'limit',
                'owner': 'liwan_platform',
                'module': 'liwan_platform',
            },
            {
                'key': 'branches.extra_limit',
                'type': 'limit',
                'owner': 'liwan_platform',
                'module': 'liwan_platform',
            },
        )

    @api.model
    def _liwan_module_definitions(self):
        return ()

    @api.model
    def _liwan_validate_definitions(self, definitions, kind):
        seen = {}
        for item in definitions:
            key = item.get('key') if kind == 'feature' else item.get('id')
            if not key or not isinstance(key, str):
                raise ValidationError(self.env._(
                    'liwan_platform: %(kind)s definition is missing an id',
                    kind=kind,
                ))
            if key in seen:
                raise ValidationError(self.env._(
                    'liwan_platform: duplicate %(kind)s key %(key)s',
                    kind=kind, key=key,
                ))
            seen[key] = item
            if kind == 'feature':
                if item.get('type') not in FEATURE_TYPES:
                    raise ValidationError(self.env._(
                        'liwan_platform: feature %(key)s has invalid type',
                        key=key,
                    ))
                if not item.get('owner') or not item.get('module'):
                    raise ValidationError(self.env._(
                        'liwan_platform: feature %(key)s is missing owner or module',
                        key=key,
                    ))
        if kind == 'feature':
            self._liwan_validate_hierarchy(seen)
        return seen

    @api.model
    def _liwan_validate_hierarchy(self, definitions):
        """Refuse an inconsistent application tree: DEFINITIONS maps each feature key to its definition."""
        described = {
            key: item for key, item in definitions.items()
            if any(field in item for field in HIERARCHY_FIELDS)
        }
        for key, item in described.items():
            if item['type'] != 'boolean':
                raise ValidationError(self.env._(
                    'liwan_platform: feature %(key)s is a limit and cannot have a parent, requires or presets',
                    key=key,
                ))
            self._liwan_validate_parent(key, item, definitions)
            self._liwan_validate_requires(key, item, definitions)
        for key, item in described.items():
            self._liwan_validate_acyclic(key, definitions)
            self._liwan_validate_presets(key, item, definitions)

    @api.model
    def _liwan_validate_parent(self, key, item, definitions):
        if 'parent' not in item:
            return
        parent_key = item['parent']
        parent = definitions.get(parent_key)
        if not parent:
            raise ValidationError(self.env._(
                'liwan_platform: feature %(key)s has an unknown parent %(parent)s',
                key=key, parent=parent_key,
            ))
        if parent['type'] != 'boolean':
            raise ValidationError(self.env._(
                'liwan_platform: feature %(key)s has a parent %(parent)s that is not a boolean',
                key=key, parent=parent_key,
            ))
        if 'parent' in parent:
            raise ValidationError(self.env._(
                'liwan_platform: feature %(key)s has a parent %(parent)s that has a parent itself',
                key=key, parent=parent_key,
            ))
        if parent['owner'] != item['owner']:
            raise ValidationError(self.env._(
                'liwan_platform: feature %(key)s has a parent %(parent)s of another owner',
                key=key, parent=parent_key,
            ))
        if not item.get('label_ar') or not item.get('label_en'):
            raise ValidationError(self.env._(
                'liwan_platform: feature %(key)s has a parent and needs both label_ar and label_en',
                key=key,
            ))

    @api.model
    def _liwan_validate_requires(self, key, item, definitions):
        if 'requires' not in item:
            return
        if 'parent' not in item:
            raise ValidationError(self.env._(
                'liwan_platform: feature %(key)s has requires but no parent',
                key=key,
            ))
        for needed in item['requires']:
            if needed not in definitions:
                raise ValidationError(self.env._(
                    'liwan_platform: feature %(key)s requires an unknown feature %(needed)s',
                    key=key, needed=needed,
                ))
            if definitions[needed].get('parent') != item['parent']:
                raise ValidationError(self.env._(
                    'liwan_platform: feature %(key)s requires %(needed)s, which has a different parent',
                    key=key, needed=needed,
                ))

    @api.model
    def _liwan_validate_acyclic(self, key, definitions):
        reached = set()
        pending = list(definitions[key].get('requires', ()))
        while pending:
            needed = pending.pop()
            if needed == key:
                raise ValidationError(self.env._(
                    'liwan_platform: feature %(key)s requires itself through a dependency cycle',
                    key=key,
                ))
            if needed not in reached:
                reached.add(needed)
                pending.extend(definitions[needed].get('requires', ()))

    @api.model
    def _liwan_validate_presets(self, key, item, definitions):
        if 'presets' not in item:
            return
        if 'parent' in item:
            raise ValidationError(self.env._(
                'liwan_platform: feature %(key)s has a parent and cannot have presets',
                key=key,
            ))
        seen = set()
        for preset in item['presets']:
            preset_id = preset['id']
            if preset_id in seen:
                raise ValidationError(self.env._(
                    'liwan_platform: feature %(key)s repeats the preset %(preset)s',
                    key=key, preset=preset_id,
                ))
            seen.add(preset_id)
            self._liwan_validate_preset_features(key, preset, definitions)

    @api.model
    def _liwan_validate_preset_features(self, key, preset, definitions):
        for feature in preset['features']:
            definition = definitions.get(feature)
            if not definition or definition.get('parent') != key:
                raise ValidationError(self.env._(
                    'liwan_platform: preset %(preset)s of %(key)s lists %(feature)s, which is not its child',
                    preset=preset['id'], key=key, feature=feature,
                ))
            for needed in definition.get('requires', ()):
                if needed not in preset['features']:
                    raise ValidationError(self.env._(
                        'liwan_platform: preset %(preset)s of %(key)s lists %(feature)s without %(needed)s, which it requires',
                        preset=preset['id'], key=key, feature=feature, needed=needed,
                    ))

    @api.model
    def _liwan_feature_map(self):
        definitions = self._liwan_feature_definitions()
        return self._liwan_validate_definitions(definitions, 'feature')

    @api.model
    def _liwan_module_map(self):
        definitions = self._liwan_module_definitions()
        return self._liwan_validate_definitions(definitions, 'module')

    @api.model
    def _liwan_installed_module_ids(self):
        declared = tuple(self._liwan_module_map())
        if not declared:
            return ()
        # The stock cached map of installed modules: it serves every caller, including the public
        # user of a feature-gated public route, who has no read access to ir.module.module.
        installed = self.env['ir.module.module']._installed()
        return tuple(module_id for module_id in sorted(declared) if module_id in installed)

    @api.model
    def _liwan_boolean_keys(self):
        return tuple(
            key for key, item in self._liwan_feature_map().items()
            if item['type'] == 'boolean'
        )

    @api.model
    def _liwan_limit_keys(self):
        return tuple(
            key for key, item in self._liwan_feature_map().items()
            if item['type'] == 'limit'
        )

    @api.model
    def _liwan_feature_parent(self, key):
        """The root key of the application KEY is a module of, or None."""
        return self._liwan_feature_map().get(key, {}).get('parent')

    @api.model
    def _liwan_feature_requires(self, key):
        """The sibling keys that must be on when KEY is on."""
        return self._liwan_feature_map().get(key, {}).get('requires', ())

    @api.model
    def _liwan_feature_children(self, key):
        """The module keys of the application whose root is KEY, in definition order."""
        return tuple(
            child for child, item in self._liwan_feature_map().items()
            if item.get('parent') == key
        )

    @api.model
    def _liwan_feature_presets(self, key):
        """The starting sets of modules the application whose root is KEY offers."""
        return self._liwan_feature_map().get(key, {}).get('presets', ())
