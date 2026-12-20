# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Refuse the upgrade while a lapsed trial has no fallback to serve: nothing is guessed and nothing is changed."""
from odoo.exceptions import UserError
from odoo.fields import Datetime
from odoo.tools import sql


def migrate(cr, version):
    if not version or not sql.column_exists(cr, 'liwan_tenant_profile', 'trial_ends_at'):
        return  # a database below 19.0.1.10.0 never had a trial date: nothing to settle
    cr.execute(
        '''
        SELECT id FROM liwan_tenant_profile
         WHERE trial_ends_at <= %s
           AND (jsonb_typeof(post_trial_features) IS DISTINCT FROM 'object' OR coalesce(post_trial_digest, '') = '')
        ''',
        [Datetime.now()],
    )
    ids = [row[0] for row in cr.fetchall()]
    if ids:
        raise UserError(f'Tenant profile {ids} has a lapsed trial without its fallback policy; settle it before upgrading.')
