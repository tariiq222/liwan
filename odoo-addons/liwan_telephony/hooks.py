# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What removing the addon leaves on the pbx (design 4.4).

An uninstalled addon holds no policy and no sweep, while the dialplan keeps reading the policy row in the pbx database:
a row left at ``always`` would keep recording every call of a database that no longer keeps the audio. The hook runs
while the models and the installed settings record are still there, and sends what a save sends — the off policy, then
the stop of the calls that are up — so the pbx ends where the product does.
"""
import logging
import time

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_telephony.models.telephony_settings import RECORDING_CONFIG_PATH

_logger = logging.getLogger(__name__)

# A removed addon has no announcement to play: the policy is off, so nothing reads the field.
UNINSTALLED_POLICY = {'policy': 'off', 'announce': False}


def uninstall_hook(env):
    """Turn recording off on the agent and stop the calls that are up, before the addon's records go.

    A deployment with no agent configured has nothing to tell: the hook returns the way a save does. A refused request
    is a logged warning naming the database, and the uninstall still runs: an addon that cannot be removed would be a
    worse trap than a pbx left recording, which the operator sees in the log.
    """
    agent = env['liwan.telephony.agent']
    config = agent._liwan_config()
    if not (config[0] and config[1]):
        return
    database = env.cr.dbname
    try:
        agent._liwan_request('PUT', RECORDING_CONFIG_PATH, {'database': database, **UNINSTALLED_POLICY}, config=config)
    except ApiError as error:
        _logger.warning(
            'liwan_telephony: the agent did not take the off policy of database %s on uninstall: %s',
            database, error.message,
        )
    agent._liwan_stop_recordings(config=config)

    for publication in env['liwan.telephony.ivr'].search([]):
        revision = max(time.time_ns() // 1000, int(publication.cell_revision) + 1)
        payload = {'database': database, 'revision': revision, 'menus': [], 'bindings': [], 'closed_prompt_id': None, 'prompts': []}
        try:
            answer = agent._liwan_request('PUT', f'/routing/ivr/{publication.company_id.id}', payload, config=config)
            if answer.get('revision') != revision or answer.get('company_id') != publication.company_id.id:
                _logger.warning('IVR withdrawal on uninstall was not confirmed for company %s', publication.company_id.id)
        except ApiError as error:
            _logger.warning('IVR withdrawal on uninstall failed for company %s: %s', publication.company_id.id, error.code)
