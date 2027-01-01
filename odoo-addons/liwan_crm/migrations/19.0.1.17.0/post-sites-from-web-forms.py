# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api
from odoo.exceptions import UserError
from odoo.tools.sql import column_exists

from odoo.addons.liwan_crm.models.crm_site_form import DEFAULT_FORM
from odoo.addons.liwan_crm.models.integration_registry import (
    INTAKE_MODEL,
    LEAD_FORM_COMPONENT,
)
from odoo.addons.liwan_integrations_sa.models.constants import (
    SITE_MODEL,
    TURNSTILE_PROVIDER,
)


def migrate(cr, version):
    """Every publishable key of a web form becomes the key of a website with one form, and keeps its value.

    The integrations service has made its tables before this (CRM depends on it), and its own ``end-`` script, which runs
    once every addon is upgraded, refuses a publishable key that is still bound to anything but a website.
    """
    # Without the old columns there is no old layout: an earlier run removed them, or the intakes are new here.
    if not version or not column_exists(cr, 'crm_lead_intake', 'per_client_limit_per_minute'):
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    for key in _web_form_keys(cr):
        site = _create_site(env, key)
        # The binding and the scopes of a key are fixed in the model: this one move replaces them in place.
        cr.execute(
            'UPDATE liwan_integration_key SET bound_model = %s, bound_res_id = %s, scopes = NULL, active = true WHERE id = %s',
            [SITE_MODEL, site.id, key['id']],
        )
    env.invalidate_all()
    cr.execute('ALTER TABLE crm_lead_intake DROP COLUMN human_check, DROP COLUMN per_client_limit_per_minute')


def _web_form_keys(cr):
    """The publishable keys bound to an intake, with the intake's visitor limit; stops at any whose intake is no web form."""
    cr.execute(
        '''
        SELECT k.id, k.name, k.company_id, k.active, i.id AS intake_id, i.mode, i.per_client_limit_per_minute AS visitor_limit
          FROM liwan_integration_key k
          LEFT JOIN crm_lead_intake i ON i.id = k.bound_res_id AND i.company_id = k.company_id
         WHERE k.kind = 'publishable' AND k.bound_model = %s
         ORDER BY k.id
        ''',
        [INTAKE_MODEL],
    )
    keys = cr.dictfetchall()
    stuck = ', '.join(f'{key["id"]} ({key["name"]})' for key in keys if key['mode'] != 'web_form')
    if stuck:
        message = (
            f'Publishable integration keys {stuck} name a lead intake that is missing or is not a web form: delete these keys,'
            ' then upgrade again.'
        )
        raise UserError(message)
    return keys


def _create_site(env, key):
    """The website of ``key``: its one form leads to the key's intake, and it is off when the key was."""
    company_id = key['company_id']
    connection = env['liwan.integration.connection'].search([
        ('company_id', '=', company_id), ('provider', '=', TURNSTILE_PROVIDER), ('state', '=', 'connected'),
    ], order='id', limit=1)
    site = env[SITE_MODEL].with_company(company_id).create({
        'name': key['name'], 'company_id': company_id, 'active': key['active'],
        'human_check_connection_id': connection.id, 'visitor_limit_per_minute': key['visitor_limit'],
        'component_ids': [Command.create({'component': LEAD_FORM_COMPONENT})],
        'crm_form_ids': [Command.create({'name': DEFAULT_FORM, 'intake_id': key['intake_id']})],
    })
    env.flush_all()
    return site
