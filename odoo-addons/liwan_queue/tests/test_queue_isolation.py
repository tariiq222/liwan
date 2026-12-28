# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
import re
from pathlib import Path

from odoo.modules.module import get_manifest
from odoo.tests import TransactionCase, tagged

ADDON = Path(__file__).parents[1]
LAYERS = ADDON.parents[1] / 'tools' / 'arch_layers.json'
# The ranks of the applications and the bridges.
APPLICATION_AND_BRIDGE_RANKS = (4, 5)


@tagged('post_install', '-at_install', 'liwan')
class TestQueueIsolation(TransactionCase):

    def test_the_addon_depends_on_the_foundation_and_notify_only(self):
        self.assertEqual(get_manifest('liwan_queue')['depends'], ['liwan_api', 'liwan_notify'])

    def test_no_application_or_bridge_is_needed_by_the_suite(self):
        ranks = json.loads(LAYERS.read_text())['ranks']
        others = [name for name, rank in ranks.items() if rank in APPLICATION_AND_BRIDGE_RANKS and name != ADDON.name]
        self.assertTrue(others)
        named = re.compile(r'\b(%s)\b' % '|'.join(others))
        for path in sorted(ADDON.rglob('*')):
            if path.suffix in ('.py', '.xml', '.csv', '.po'):
                self.assertIsNone(named.search(path.read_text()), str(path.relative_to(ADDON)))
