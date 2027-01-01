# Part of Odoo. See LICENSE file for full copyright and licensing details.
# The Turnstile connection moved from liwan_crm to this addon: take over the access rows and the rules of the integration key
# identity before the security files load, so the same rows are updated and the upgrade of liwan_crm deletes none of them.
from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_api.models.removed_addons import hand_over_xml_ids

NAMES = [
    'access_liwan_integration_connection_integration_key',
    'access_liwan_integration_secret_integration_key',
    'rule_liwan_integration_connection_turnstile_integration_key',
    'rule_liwan_integration_secret_turnstile_integration_key',
]


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    hand_over_xml_ids(env, 'liwan_crm', 'liwan_integrations_sa', NAMES)
