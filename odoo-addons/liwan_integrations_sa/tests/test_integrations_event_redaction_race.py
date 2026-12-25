# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from .events_race_common import EventRaceMixin


@tagged('post_install', '-at_install', 'liwan')
class TestEventRedactionRace(EventRaceMixin, TransactionCase):
    """The three steps of the integrations service against concurrent emitters and deliveries."""
