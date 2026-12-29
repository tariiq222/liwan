# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Hooks that link tickets to the records of other applications.

The queue application knows no other application. A bridge addon inherits this model and extends the hooks through
``super()``, answering only while its application's feature is on; without one the queue owns every step and a link is
an opaque reference. Every hook runs in the caller's environment and is asked on each use: no answer is stored.
"""
from odoo import api, models

EVENTS = ('issued', 'called', 'service_started', 'step_left', 'ticket_closed')


class LiwanQueueLinks(models.AbstractModel):
    _name = 'liwan.queue.links'
    _description = 'Queue ticket links to other applications'
    _liwan_scope = 'global'

    @api.model
    def _liwan_link_kinds(self):
        """The link kinds a ticket may be given."""
        return frozenset()

    @api.model
    def _liwan_promised_times(self, tickets):
        """``{ticket_id: datetime}`` (naive UTC) of the TICKETS that have an appointment."""
        return {}

    @api.model
    def _liwan_service_owner(self, step):
        """The link kind that owns the service of STEP, or None when the queue owns it."""
        return

    @api.model
    def _liwan_on_step_event(self, step, event):
        """React to EVENT, one of ``EVENTS``, on STEP."""

    @api.model
    def _liwan_dump_link(self, link):
        """The wire shape of LINK; a consumer adds what it shows for its own kind."""
        return {'kind': link.kind}

    @api.model
    def _liwan_kiosk_check_in(self, company):
        """Whether the kiosks of COMPANY offer a check-in."""
        return False
