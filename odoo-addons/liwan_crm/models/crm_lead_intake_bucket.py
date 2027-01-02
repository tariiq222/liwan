# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The request counter of one intake for one minute: its own limit, on top of the key's and the visitor's.

Raw SQL on this table of ours, for the reason the integration key buckets use it (``liwan_integrations_sa``,
``models/integration_key_usage.py``): the ORM cannot do an atomic in-place counter. One ``INSERT ... ON CONFLICT DO
UPDATE ... RETURNING`` on a cursor of its own at READ COMMITTED, committed at once, so no count is lost between two
requests, no replayable serialization failure reaches a request and no row lock is held through the handler.
"""
from datetime import timedelta

from psycopg2.extensions import TRANSACTION_STATUS_IDLE

from odoo import api, fields, models

from odoo.addons.liwan_integrations_sa.models.integration_key_usage import minute_of

SECONDS_PER_MINUTE = 60
RETENTION = timedelta(hours=24)


class CrmLeadIntakeBucket(models.Model):
    _name = 'liwan.crm.lead.intake.bucket'
    _description = 'CRM lead intake rate bucket'
    _liwan_scope = 'company'
    _order = 'minute desc, id desc'

    intake_id = fields.Many2one('crm.lead.intake', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='intake_id.company_id', store=True, index=True)
    minute = fields.Datetime(required=True, index=True)
    request_count = fields.Integer(required=True, default=0)

    _intake_minute_unique = models.Constraint('UNIQUE(intake_id, minute)', 'An intake has one bucket per minute.')

    @api.model
    def _liwan_charge(self, intake, now=None):
        """Count one request of ``intake``; the whole seconds to wait when it is over its ``rate_limit_per_minute``, else 0."""
        now = now or fields.Datetime.now()
        with self.env.registry.cursor() as cr:
            # Only a transaction that has not begun can choose its level: a test hands out a savepoint inside its own
            # transaction here, which has no concurrent writer.
            if cr.connection.info.transaction_status == TRANSACTION_STATUS_IDLE:
                cr.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
            cr.execute(
                """
                INSERT INTO liwan_crm_lead_intake_bucket AS b (intake_id, company_id, minute, request_count)
                VALUES (%s, %s, %s, 1)
                ON CONFLICT (intake_id, minute) DO UPDATE SET request_count = b.request_count + 1
                RETURNING request_count
                """,
                [intake.id, intake.company_id.id, minute_of(now)],
            )
            count = cr.fetchone()[0]
        return 0 if count <= intake.rate_limit_per_minute else SECONDS_PER_MINUTE - now.second

    @api.model
    def _liwan_purge_old(self):
        """Delete the buckets older than 24 hours (the cron, as the cron's own user)."""
        self.search([('minute', '<', fields.Datetime.now() - RETENTION)]).unlink()
