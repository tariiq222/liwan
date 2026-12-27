"""Keep Finance audit actions in sync across the Odoo model, the web contract and both locale files.

Every row returned by ``GET /api/v1/finance/audit-events`` is parsed with ``FinanceAuditActionSchema`` in
``packages/contracts/src/finance/audit.ts`` and rendered with ``financeGovernance.audit.actions.<action>``
in ``apps/web/i18n/locales/{ar,en}/finance-governance.json``. A single missing action breaks the whole page.
"""
import ast
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUDIT_MODEL_REL = 'odoo-addons/liwan_finance/models/audit_event.py'
AUDIT_CONTRACT_REL = 'packages/contracts/src/finance/audit.ts'
LOCALE_RELS = {
    'ar': 'apps/web/i18n/locales/ar/finance-governance.json',
    'en': 'apps/web/i18n/locales/en/finance-governance.json',
}

CONTRACT_ENUM_RE = re.compile(r'FinanceAuditActionSchema\s*=\s*z\.enum\(\s*\[(.*?)\]\s*\)', re.DOTALL)
STRING_LITERAL_RE = re.compile(r"'([^'\\]+)'|\"([^\"\\]+)\"")
BLOCK_COMMENT_RE = re.compile(r'/\*.*?\*/', re.DOTALL)
LINE_COMMENT_RE = re.compile(r'//[^\n]*')


def _module_literals(tree):
    literals = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            try:
                value = ast.literal_eval(node.value)
            except (SyntaxError, ValueError):
                continue
            for target in node.targets:
                if isinstance(target, ast.Name):
                    literals[target.id] = value
    return literals


def _is_selection_call(node):
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    return (isinstance(func, ast.Attribute) and func.attr == 'Selection') or (
        isinstance(func, ast.Name) and func.id == 'Selection'
    )


def _is_audit_event_class(node):
    if node.name == 'LiwanFinanceAuditEvent':
        return True
    for stmt in node.body:
        if isinstance(stmt, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == '_name' for target in stmt.targets
        ):
            try:
                if ast.literal_eval(stmt.value) == 'liwan.finance.audit.event':
                    return True
            except (SyntaxError, ValueError):
                continue
    return False


def model_actions(source):
    """Action keys declared on ``LiwanFinanceAuditEvent.action = fields.Selection(...)``."""
    tree = ast.parse(source)
    literals = _module_literals(tree)
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or not _is_audit_event_class(node):
            continue
        for stmt in node.body:
            if not isinstance(stmt, ast.Assign) or not any(
                isinstance(target, ast.Name) and target.id == 'action' for target in stmt.targets
            ):
                continue
            if not _is_selection_call(stmt.value):
                continue
            selection_node = stmt.value.args[0] if stmt.value.args else next(
                (kw.value for kw in stmt.value.keywords if kw.arg == 'selection'),
                None,
            )
            if selection_node is None:
                raise AssertionError(f'{AUDIT_MODEL_REL}: action fields.Selection has no choices argument')
            if isinstance(selection_node, ast.Name) and selection_node.id in literals:
                pairs = literals[selection_node.id]
            else:
                pairs = ast.literal_eval(selection_node)
            if not isinstance(pairs, (list, tuple)) or not pairs:
                raise AssertionError(f'{AUDIT_MODEL_REL}: action fields.Selection must be a non-empty list of pairs')
            actions = []
            for pair in pairs:
                if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not isinstance(pair[0], str):
                    raise AssertionError(f'{AUDIT_MODEL_REL}: unexpected Selection item {pair!r}')
                actions.append(pair[0])
            return actions
    raise AssertionError(f'{AUDIT_MODEL_REL}: could not find LiwanFinanceAuditEvent.action = fields.Selection(...)')


def contract_actions(source):
    """Action keys declared in ``FinanceAuditActionSchema = z.enum([...])``."""
    cleaned = LINE_COMMENT_RE.sub('', BLOCK_COMMENT_RE.sub('', source))
    match = CONTRACT_ENUM_RE.search(cleaned)
    if not match:
        raise AssertionError(f'{AUDIT_CONTRACT_REL}: could not find FinanceAuditActionSchema = z.enum([...])')
    actions = [single or double for single, double in STRING_LITERAL_RE.findall(match.group(1))]
    if not actions:
        raise AssertionError(f'{AUDIT_CONTRACT_REL}: FinanceAuditActionSchema enum is empty')
    return actions


def locale_actions(source, path_label):
    data = json.loads(source)
    actions = data.get('financeGovernance', {}).get('audit', {}).get('actions')
    if not isinstance(actions, dict):
        raise AssertionError(f'{path_label}: missing financeGovernance.audit.actions object')
    return actions


def _duplicates(items):
    seen = set()
    dupes = set()
    for item in items:
        if item in seen:
            dupes.add(item)
        seen.add(item)
    return sorted(dupes)


def find_mismatches(model, contract, locales):
    """Return actionable error messages when model, contract and locale action sets diverge."""
    problems = []
    if dupes := _duplicates(model):
        problems.append(f'Duplicate action(s) in {AUDIT_MODEL_REL}: {", ".join(dupes)}')
    if dupes := _duplicates(contract):
        problems.append(f'Duplicate action(s) in {AUDIT_CONTRACT_REL}: {", ".join(dupes)}')

    model_set = set(model)
    contract_set = set(contract)

    if missing_in_contract := sorted(model_set - contract_set):
        problems.append(
            f'Action(s) in {AUDIT_MODEL_REL} missing from {AUDIT_CONTRACT_REL} '
            f'(add them to FinanceAuditActionSchema in {AUDIT_CONTRACT_REL}): '
            f'{", ".join(missing_in_contract)}',
        )
    if extra_in_contract := sorted(contract_set - model_set):
        problems.append(
            f'Action(s) in {AUDIT_CONTRACT_REL} missing from {AUDIT_MODEL_REL} '
            f'(remove them from {AUDIT_CONTRACT_REL} or add them to {AUDIT_MODEL_REL}): '
            f'{", ".join(extra_in_contract)}',
        )

    for language, labels in locales.items():
        locale_path = LOCALE_RELS[language]
        if missing_labels := sorted(
            action for action in model_set
            if not isinstance(labels.get(action), str) or not labels[action].strip()
        ):
            problems.append(
                f'Action(s) missing a financeGovernance.audit.actions label in {locale_path} '
                f'(add labels in {locale_path}): {", ".join(missing_labels)}',
            )
        if extra_labels := sorted(set(labels) - model_set):
            problems.append(
                f'Extra financeGovernance.audit.actions key(s) in {locale_path} not in {AUDIT_MODEL_REL} '
                f'(remove them from {locale_path} or add them to {AUDIT_MODEL_REL}): '
                f'{", ".join(extra_labels)}',
            )

    return problems


class FinanceAuditActionsTest(unittest.TestCase):
    def test_model_contract_and_locales_are_in_sync(self):
        model = model_actions((ROOT / AUDIT_MODEL_REL).read_text(encoding='utf-8'))
        contract = contract_actions((ROOT / AUDIT_CONTRACT_REL).read_text(encoding='utf-8'))
        locales = {
            language: locale_actions((ROOT / rel).read_text(encoding='utf-8'), rel)
            for language, rel in LOCALE_RELS.items()
        }
        problems = find_mismatches(model, contract, locales)
        self.assertEqual(problems, [], '\n'.join(problems))

    def test_reports_missing_contract_and_locale_actions_with_file_paths(self):
        model_src = """
class LiwanFinanceAuditEvent(models.Model):
    _name = 'liwan.finance.audit.event'
    action = fields.Selection([
        ('company_written', 'Company setup changed'),
        ('new_action', 'New action'),
    ], required=True)
"""
        contract_src = "export const FinanceAuditActionSchema = z.enum([\n  'company_written',\n])\n"
        model = model_actions(model_src)
        contract = contract_actions(contract_src)
        locales = {
            'ar': {'company_written': 'تعديل إعدادات الشركة'},
            'en': {'company_written': 'Company settings changed'},
        }
        problems = find_mismatches(model, contract, locales)
        self.assertEqual(len(problems), 3)
        self.assertIn(AUDIT_CONTRACT_REL, problems[0])
        self.assertIn('new_action', problems[0])
        self.assertIn(LOCALE_RELS['ar'], problems[1])
        self.assertIn('new_action', problems[1])
        self.assertIn(LOCALE_RELS['en'], problems[2])
        self.assertIn('new_action', problems[2])

    def test_reports_extra_contract_and_locale_actions_with_file_paths(self):
        problems = find_mismatches(
            ['company_written'],
            ['company_written', 'stale_action'],
            {
                'ar': {'company_written': 'تعديل إعدادات الشركة', 'stale_action': 'قديم'},
                'en': {'company_written': 'Company settings changed'},
            },
        )
        self.assertEqual(len(problems), 2)
        self.assertIn(AUDIT_CONTRACT_REL, problems[0])
        self.assertIn(AUDIT_MODEL_REL, problems[0])
        self.assertIn('stale_action', problems[0])
        self.assertIn(LOCALE_RELS['ar'], problems[1])
        self.assertIn('stale_action', problems[1])


if __name__ == '__main__':
    unittest.main()
