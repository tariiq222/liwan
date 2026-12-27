"""The evaluation harness scores against the tools the addons register: its snapshot must not drift from them."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ai_eval_catalog


class AiEvalCatalogTest(unittest.TestCase):
    def test_the_committed_snapshot_is_current(self):
        self.assertEqual(ai_eval_catalog.main(['--check']), 0, 'run python3 tools/ai_eval_catalog.py')

    def test_a_drifted_snapshot_fails_the_check(self):
        with tempfile.TemporaryDirectory() as folder:
            stale = Path(folder) / 'catalog.json'
            stale.write_text(ai_eval_catalog.render().replace('pmo.update_task_state', 'pmo.set_task_state'), encoding='utf-8')
            with mock.patch.object(ai_eval_catalog, 'OUTPUT', stale), mock.patch('sys.stderr'):
                self.assertEqual(ai_eval_catalog.main(['--check']), 1)

    def test_every_tool_belongs_to_a_registered_agent_and_no_odoo_stub_is_left(self):
        catalog = ai_eval_catalog.snapshot()
        agents = {agent['key'] for agent in catalog['agents']}
        orphans = [tool['name'] for tool in catalog['tools'] if not tool['platform'] and tool['name'].split('.')[0] not in agents]
        self.assertEqual(orphans, [])
        self.assertNotIn('odoo', sys.modules)


if __name__ == '__main__':
    unittest.main()
