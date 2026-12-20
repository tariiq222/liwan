# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Retire the post-trial fallback: the tenant holds no trial date, the control plane ends a trial by a delivery.

Runs in the module's own transaction, so Odoo records the new version only after all of it succeeded and a failure
anywhere rolls the whole step back for the next upgrade. A workspace whose fallback was already applied needs nothing.
One whose trial end had passed without the fallback (the cron had not run yet) was already served the fallback by the
read path: it is written here exactly as it was served, so the tenant keeps the access it had and gains none. One
whose trial is still running keeps the trial policy; the control plane ends it. Odoo drops the four columns after
every module is upgraded. The cron, its server action and their ``noupdate`` records outlive the data file, so they are
removed here.
"""
import logging

from psycopg2.extras import Json

from odoo import SUPERUSER_ID, api
from odoo.fields import Datetime
from odoo.tools import sql

_logger = logging.getLogger(__name__)
LEDGER_PREFIXES = ('ai.balance.', 'ai.allowance.')
CRON_RECORDS = ('ir_cron_apply_post_trial', 'ir_cron_apply_post_trial_ir_actions_server')


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    if sql.column_exists(cr, 'liwan_tenant_profile', 'trial_ends_at') and _apply_lapsed_fallback(cr):
        env.invalidate_all()
        service = env['liwan.entitlement.service']
        service._liwan_invalidate_storage_plan()
        service._liwan_recount_storage()
        service._liwan_settle_excess()
    for name in CRON_RECORDS:  # the cron first: it holds the server action
        record = env.ref(f'liwan_platform.{name}', raise_if_not_found=False)
        if record:
            record.unlink()


def _apply_lapsed_fallback(cr):
    """Write what the read path served for every lapsed trial (the pre- script refused a row it could not serve)."""
    cr.execute(
        'SELECT id, features, retained_read_features, post_trial_features, post_trial_digest '
        'FROM liwan_tenant_profile WHERE trial_ends_at <= %s',
        [Datetime.now()],
    )
    rows = cr.fetchall()
    for profile_id, live, retained, fallback, digest in rows:
        ledger = {key: value for key, value in (live or {}).items() if key.startswith(LEDGER_PREFIXES)}
        served = {**fallback, **ledger}
        retained = list(retained or [])
        retained += [key for key, value in served.items() if value is True and key not in retained]
        cr.execute(
            'UPDATE liwan_tenant_profile SET features = %s, retained_read_features = %s, commercial_digest = %s, '
            'commercial_valid_until = NULL, policy_revision = policy_revision + 1 WHERE id = %s',
            [Json(served), Json(retained), digest, profile_id],
        )
        _logger.warning('post-trial fallback applied on tenant profile %s: it needs a new revision delivery (runbook 4.4)', profile_id)
    return bool(rows)
