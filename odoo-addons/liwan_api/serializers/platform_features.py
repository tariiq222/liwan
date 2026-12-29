# Part of Odoo. See LICENSE file for full copyright and licensing details.


def _dump_preset(preset):
    return {
        'id': preset['id'],
        'label_ar': preset['label_ar'],
        'label_en': preset['label_en'],
        'features': list(preset['features']),
    }


def dump_features(registry):
    """Every registered feature in definition order, with its place in its application."""
    return [{
        'key': key,
        'type': definition['type'],
        'owner': definition['owner'],
        'parent': registry._liwan_feature_parent(key),
        'requires': list(registry._liwan_feature_requires(key)),
        'label_ar': definition.get('label_ar'),
        'label_en': definition.get('label_en'),
        'off_warning_ar': definition.get('off_warning_ar'),
        'off_warning_en': definition.get('off_warning_en'),
        'presets': [_dump_preset(preset) for preset in registry._liwan_feature_presets(key)],
    } for key, definition in registry._liwan_feature_map().items()]
