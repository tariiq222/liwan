"""The confirmation card names states and options by the labels the web pages show; this keeps the two in step.

The Python labels sit in Odoo addons that cannot be imported here, so their literals are read from the source.
"""
import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCALES = ROOT / 'apps/web/i18n/locales'
ADDONS = ROOT / 'odoo-addons'
LANGUAGES = ('ar', 'en')


def locale(language, name):
    return json.loads((LOCALES / language / f'{name}.json').read_text(encoding='utf-8'))


def module_literal(path, name):
    """The value of the module-level assignment ``name`` in the file at ``path``, when it is a literal."""
    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == name for target in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f'{path} has no module-level {name}')


def option_labels(path):
    """Every ``option_labels={...}`` literal of the file at ``path``, in source order."""
    return [
        ast.literal_eval(keyword.value)
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))) if isinstance(node, ast.Call)
        for keyword in node.keywords if keyword.arg == 'option_labels'
    ]


def walk(data, path):
    for key in path:
        data = data[key]
    return data


class AiPreviewLabelsTest(unittest.TestCase):
    def test_task_state_labels_equal_the_task_pages_labels(self):
        labels = module_literal(ADDONS / 'liwan_pmo/models/ai_agent.py', 'TASK_STATE_LABELS')
        states = module_literal(ADDONS / 'liwan_pmo/serializers/task.py', 'STATE_TO_API')
        self.assertEqual(set(labels), set(states.values()))
        for language in LANGUAGES:
            web = locale(language, 'tasks')['tasks']['state']
            self.assertEqual({state: label[language] for state, label in labels.items()}, web, language)

    def test_setting_option_labels_equal_the_settings_pages_labels(self):
        ai_labels, = option_labels(ADDONS / 'liwan_ai/models/setup_agent.py')
        visibility, after_attempts = option_labels(ADDONS / 'liwan_crm/models/ai_agent.py')
        # (declared labels, locale file, path to the block that holds the labels, the web key of each option)
        cases = (
            (ai_labels, 'ai', ('ai', 'settings', 'policy', 'external'), {'draft_only': 'draft_only', 'approve': 'approve'}),
            (visibility, 'crm', ('crm', 'settings', 'privacy'), {'own': 'own', 'all': 'all'}),
            (after_attempts, 'crm', ('crm', 'settings', 'followup'), {'lost': 'afterLost', 'manager': 'afterManager'}),
        )
        for labels, name, path, keys in cases:
            self.assertEqual(set(labels), set(keys))
            for language in LANGUAGES:
                web = walk(locale(language, name), path)
                self.assertEqual({option: label[language] for option, label in labels.items()},
                                 {option: web[key] for option, key in keys.items()}, (name, path, language))


if __name__ == '__main__':
    unittest.main()
