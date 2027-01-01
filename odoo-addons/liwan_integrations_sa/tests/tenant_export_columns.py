# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The columns each tenant export dataset of this addon writes, pinned.

Every dataset names its columns in an allowlist. A change to one fails the test that compares them with this file until someone
decides whether the new column belongs in an export a tenant takes away.
"""
COLUMNS = {
    'integrations_sites': (
        'id',
        'name',
        'active',
        'company_id',
        'human_check_connection_id',
        'visitor_limit_per_minute',
        'create_date',
        'write_date',
    ),
    'integrations_site_components': (
        'id',
        'site_id',
        'component',
        'company_id',
        'create_date',
        'write_date',
    ),
    'integrations_site_keys': (
        'id',
        'bound_res_id',
        'company_id',
        'prefix',
        'allowed_origins',
        'rate_limit_per_minute',
        'rotated_at',
        'create_date',
        'write_date',
    ),
}
