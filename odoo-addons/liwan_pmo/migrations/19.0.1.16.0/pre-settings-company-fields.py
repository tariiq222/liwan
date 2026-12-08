# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Project creators and default stages live on the company only.

Before this version a company that had never saved its project settings read the global ``liwan_pmo.project_creators``
and ``liwan_pmo.default_stages`` parameters, tracked by ``liwan_pmo_settings_initialized``. This script copies those
values onto every company that never saved (a company that saved already holds its own values), then deletes both
parameters and their seed xml ids. A missing or malformed value is not copied: the field default applies, as the old reader did.
It runs before the models load so the flag column is still readable, and it is idempotent: a rerun finds no parameter.
"""
import json

CREATORS = ('managers', 'employees')
CREATORS_PARAM = 'liwan_pmo.project_creators'
STAGES_PARAM = 'liwan_pmo.default_stages'


def _param(cr, key):
    cr.execute('SELECT value FROM ir_config_parameter WHERE key = %s', [key])
    row = cr.fetchone()
    return row[0] if row else None


def _clean_stages(raw):
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        return None
    if isinstance(parsed, list) and parsed and all(
        isinstance(s, dict) and isinstance(s.get('name'), str) and s['name'].strip()
        for s in parsed
    ):
        return json.dumps([{'name': s['name'], 'fold': bool(s.get('fold'))} for s in parsed], ensure_ascii=False)
    return None


def migrate(cr, version):
    if not version:
        return
    creators = _param(cr, CREATORS_PARAM)
    stages = _clean_stages(_param(cr, STAGES_PARAM))
    if creators in CREATORS:
        cr.execute(
            'UPDATE res_company SET liwan_pmo_project_creators = %s '
            'WHERE liwan_pmo_settings_initialized IS NOT TRUE',
            [creators],
        )
    if stages:
        cr.execute(
            'UPDATE res_company SET liwan_pmo_default_stages = %s '
            'WHERE liwan_pmo_settings_initialized IS NOT TRUE',
            [stages],
        )
    cr.execute('DELETE FROM ir_config_parameter WHERE key IN %s', [(CREATORS_PARAM, STAGES_PARAM)])
    cr.execute(
        "DELETE FROM ir_model_data WHERE module = 'liwan_pmo' AND name IN %s",
        [('param_project_creators', 'param_default_stages')],
    )
