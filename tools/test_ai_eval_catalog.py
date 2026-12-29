"""The evaluation harness scores against the tools the addons register: its snapshot must not drift from them."""
import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ai_eval_catalog

REGISTRY_BASE = """
from odoo import api, models


class Base(models.AbstractModel):
    _name = 'liwan.ai.tool.registry'

    @api.model
    def _liwan_ai_tool_definitions(self):
        return ()
"""


def extension(header, value):
    return f"""
from odoo import api, models

from odoo.addons.liwan_x.models.constants import UNKNOWN


class Extension(models.AbstractModel):
    {header}

    @api.model
    def _liwan_ai_tool_definitions(self):
        return (*super()._liwan_ai_tool_definitions(), {value})
"""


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


class RegistryDiscoveryTest(unittest.TestCase):
    """Addons written here, so that each way a declaration could be missed is built."""

    def build(self, files):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        models = Path(folder.name) / 'liwan_x/models'
        for name, source in {'constants.py': '', 'base.py': REGISTRY_BASE, **files}.items():
            (models / name).parent.mkdir(parents=True, exist_ok=True)
            (models / name).write_text(source, encoding='utf-8')
        with mock.patch.object(ai_eval_catalog, 'ADDONS', Path(folder.name)):
            declaring = ai_eval_catalog._registry_modules()
            with ai_eval_catalog._stubbed_odoo(set(declaring)):
                modules = [importlib.import_module(name) for name in declaring]
                return ai_eval_catalog._definitions(modules, 'liwan.ai.tool.registry')

    def test_a_list_inherit_in_a_sub_folder_is_found(self):
        source = extension("_inherit = ['liwan.ai.tool.registry']", "'found'")
        self.assertEqual(self.build({'ai/extra.py': source}), ('found',))

    def test_a_defining_file_that_contributes_no_class_fails(self):
        with self.assertRaisesRegex(RuntimeError, 'extra: defines _liwan_ai_tool_definitions'):
            self.build({'extra.py': extension("_inherit = 'liwan.other'", "'lost'")})

    def test_the_hr_read_gate_is_enabled_in_the_catalog(self):
        source = extension("_inherit = 'liwan.ai.tool.registry'",
                           "self.env['liwan.entitlement.service']._liwan_feature_read('hr.enabled')")
        self.assertEqual(self.build({'extra.py': source}), (True,))

    def test_an_unexpected_entitlement_read_fails_the_build(self):
        source = extension("_inherit = 'liwan.ai.tool.registry'",
                           "self.env['liwan.entitlement.service']._liwan_feature_read('hr.leave')")
        with self.assertRaisesRegex(RuntimeError, 'no entitlement stub for feature: hr.leave'):
            self.build({'extra.py': source})

    def test_an_unresolved_name_in_text_fails_the_build(self):
        found = self.build({'extra.py': extension("_inherit = 'liwan.ai.tool.registry'", "f'see {UNKNOWN}'")})
        with mock.patch.object(ai_eval_catalog, 'snapshot', return_value={'tools': list(found)}):
            with self.assertRaisesRegex(RuntimeError, 'could not resolve'):
                ai_eval_catalog.render()


if __name__ == '__main__':
    unittest.main()
