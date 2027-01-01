# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every text key of CRM's website component must exist in the web locale files.

The registry names label keys that the web resolves from apps/web/i18n/locales/*/integrations.json; nothing else fails
when one of them is missing.
"""
import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / 'odoo-addons' / 'liwan_crm' / 'models' / 'integration_registry.py'
LOCALES = ROOT / 'apps' / 'web' / 'i18n' / 'locales'
PREFIX = 'integrations.sites.'
# Built by the web from the component and column names, so no registry literal spells it.
HINT_KEY = 'integrations.sites.componentHint.crm.lead_form.crm_form_ids.name'


def registry_keys() -> set[str]:
    return {
        node.value for node in ast.walk(ast.parse(REGISTRY.read_text(encoding='utf-8')))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith(PREFIX)
    }


def message(messages: dict, key: str) -> object:
    node: object = messages
    for part in key.split('.'):
        node = node.get(part) if isinstance(node, dict) else None
    return node


class SiteComponentLabelTests(unittest.TestCase):
    def test_every_component_key_has_a_text_in_both_locales(self):
        keys = registry_keys()
        self.assertTrue(keys)
        for locale in ('ar', 'en'):
            messages = json.loads((LOCALES / locale / 'integrations.json').read_text(encoding='utf-8'))
            for key in sorted(keys | {HINT_KEY}):
                with self.subTest(locale=locale, key=key):
                    text = message(messages, key)
                    self.assertTrue(isinstance(text, str) and text.strip(), f'{locale}: no text for {key}')


if __name__ == '__main__':
    unittest.main()
