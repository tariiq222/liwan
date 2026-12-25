# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The outbound events of a subscription: one per revision, carrying the full snapshot as of that revision.

A revision rises in exactly two places: the creation (revision 1, emitted by ``_liwan_create_subscription`` once the lines
exist) and ``_liwan_bump_where`` (every later bump, whichever path asked for it: a write of a snapshot field, the lines, the
customer, a product code, the delivery report). Both call ``_liwan_emit_revision`` right after the new revision is stored,
inside the business transaction, so a rolled-back change leaves no event and a transaction that bumps twice emits two events
with consecutive revisions, each with the state of its own moment. ``subscription.ended`` is the revision in which the status
became ``ended``; every other later revision is ``subscription.updated``, an ended subscription's included.
"""
from odoo import models

from . import revision_hold
from odoo.addons.liwan_subscriptions.serializers.snapshot import dump_snapshot


class LiwanSubscriptionEvents(models.Model):
    _inherit = 'liwan.subscription'

    def _liwan_customer_portal_url(self):
        """Hook: the https address of the customer's statement page with its token. None here; the statement portal
        supplies it."""
        self.ensure_one()

    def _liwan_emit_revision(self, event):
        """Emit ``event`` with the revision each of these subscriptions has just reached, in id order; under
        ``revision_hold`` they are only collected for the end of the block."""
        if revision_hold.collect(self.ids):
            return
        self.env.flush_all()
        for subscription in self.sorted('id'):
            # The event says the same whoever caused the revision (a customer edit by a user who cannot read
            # subscriptions included), so the snapshot is read with the elevation of this one documented site.
            reader = subscription.sudo()
            reader.invalidate_recordset(['line_ids'])
            events = reader.env['liwan.integration.event'].with_company(reader.company_id)
            events._liwan_emit(event, dump_snapshot(reader), reader.partner_id)
