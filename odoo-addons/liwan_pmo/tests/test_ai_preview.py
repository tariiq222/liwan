# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.models.ai_tool_registry import ISOLATE_END, ISOLATE_START
from odoo.addons.liwan_api.tests.common import skip_without_ai_engine
from odoo.addons.liwan_pmo.models.ai_agent import TASK_STATE_LABELS, TASK_STATES
from odoo.addons.liwan_pmo.tests.common import LiwanPmoCase

PREVIEW_PATH = '/api/v1/ai/tools/preview'
PORTAL = f'{ISOLATE_START}Portal{ISOLATE_END}'


def isolated(text):
    """``text`` as a sentence quotes it: wrapped in the isolate marks."""
    return f'{ISOLATE_START}{text}{ISOLATE_END}'


@tagged('post_install', '-at_install', 'liwan')
class TestPmoAiPreview(LiwanPmoCase):
    """The confirmation sentences of the two PMO write tools, built with the caller's own environment."""

    def _registry(self, user=None):
        return self.env['liwan.ai.tool.registry'].with_user(user or self.employee)

    def _task_card(self, task_id, state='done', user=None):
        return self._registry(user)._liwan_pmo_preview_update_task_state({'task_id': task_id, 'state': state})

    def _unreadable(self, task_id, state='done'):
        return {
            'ar': f"سأغيّر حالة المهمة رقم {task_id} إلى «{TASK_STATE_LABELS[state]['ar']}» (تعذّر عرض اسمها)",
            'en': f'I will change the status of task #{task_id} to "{TASK_STATE_LABELS[state]["en"]}" (its name could not be shown)',
        }

    def test_the_task_is_named_by_what_the_caller_reads(self):
        task_id = self.task_overdue.id
        self.assertEqual(self._task_card(task_id), {
            'ar': f'سأغيّر حالة المهمة «{isolated("Overdue task")}» (رقم {task_id}، مشروع «{isolated("Erada Portal")}») إلى «منجز»',
            'en': f'I will change the status of the task "{isolated("Overdue task")}" (#{task_id}, project "{isolated("Erada Portal")}") to "Done"',
        })

    def test_tasks_with_the_same_name_are_told_apart_by_number_and_project(self):
        other_project = self.env['project.project'].create({'name': 'Second project'})
        twin = self.env['project.task'].create({'name': 'Overdue task', 'project_id': other_project.id})
        first, second = self._task_card(self.task_overdue.id, user=self.manager), self._task_card(twin.id, user=self.manager)
        self.assertNotEqual(first['ar'], second['ar'])
        self.assertNotEqual(first['en'], second['en'])
        self.assertIn(f'(#{twin.id}, project "{isolated("Second project")}")', second['en'])

    def test_a_project_the_caller_cannot_read_or_that_shows_nothing_leaves_the_number_only(self):
        hidden_project = self.env['project.project'].create({
            'name': 'Hidden parent', 'privacy_visibility': 'followers', 'user_id': self.manager.id,
        })
        task = self.env['project.task'].create({
            'name': 'Open child', 'project_id': hidden_project.id, 'user_ids': [(4, self.employee.id)],
        })
        self.assertEqual(self._task_card(task.id)['en'], f'I will change the status of the task "{isolated("Open child")}" (#{task.id}) to "Done"')
        self.assertEqual(self._task_card(task.id)['ar'], f'سأغيّر حالة المهمة «{isolated("Open child")}» (رقم {task.id}) إلى «منجز»')
        self.project.name = '\u200b\u202e'
        self.assertIn(f'(#{self.task_overdue.id})', self._task_card(self.task_overdue.id)['en'])
        self.assertIn(f'(رقم {self.task_overdue.id})', self._task_card(self.task_overdue.id)['ar'])

    def test_a_name_cannot_close_its_quote_or_reorder_the_sentence(self):
        task_id = self.task_overdue.id
        for name, shown in (
            ('x» إلى «منجز', 'x› إلى ‹منجز'), ('x" to "Done', 'x″ to ″Done'), ('\u202eenod\u2067', 'enod'),
            ('a\u200bb\u2066c', 'abc'), ('first\nsecond', 'first second'),
        ):
            self.task_overdue.name = name
            card = self._task_card(task_id)
            self.assertIn(f'«{isolated(shown)}» (رقم {task_id}', card['ar'], repr(name))
            self.assertIn(f'"{isolated(shown)}" (#{task_id}', card['en'], repr(name))
            self.assertEqual((card['ar'].count('«'), card['ar'].count('»')), (3, 3), repr(name))
            self.assertEqual(card['en'].count('"'), 6, repr(name))
            for hidden in ('\u202e', '\u2067', '\u2066', '\u200b'):
                self.assertNotIn(hidden, card['ar'] + card['en'])

    def test_a_name_with_nothing_visible_gets_the_number_only_sentence(self):
        for name in ('\u200b', '\u202e\u2066', ' \n\t ', '\u200d\u200c'):
            self.task_overdue.name = name
            self.assertEqual(self._task_card(self.task_overdue.id), self._unreadable(self.task_overdue.id), repr(name))

    def test_every_state_is_named_by_its_label_in_both_languages(self):
        self.assertEqual(set(TASK_STATE_LABELS), set(TASK_STATES))
        for state, label in TASK_STATE_LABELS.items():
            card = self._task_card(self.task_overdue.id, state)
            self.assertTrue(card['ar'].endswith(f"إلى «{label['ar']}»"), state)
            self.assertTrue(card['en'].endswith(f'to "{label["en"]}"'), state)

    def test_a_missing_hidden_or_foreign_task_gets_the_same_fallback_naming_nothing(self):
        hidden_project = self.env['project.project'].create({
            'name': 'Hidden card project', 'privacy_visibility': 'followers', 'user_id': self.manager.id,
        })
        hidden = self.env['project.task'].create({
            'name': 'Hidden card task', 'project_id': hidden_project.id, 'user_ids': [(4, self.manager.id)],
        })
        company_b = self.env['res.company'].create({'name': 'Card company B'})
        self.employee.write({'company_ids': [(4, company_b.id)]})
        project_b = self.env['project.project'].create({'name': 'Foreign card project', 'company_id': company_b.id})
        foreign = self.env['project.task'].create({
            'name': 'Foreign card task', 'project_id': project_b.id, 'company_id': company_b.id,
        })
        outsider = new_test_user(self.env, login='card_outsider', name='Outsider', groups='base.group_user')
        missing = self.task_other.id + 10_000
        for task_id, user in ((missing, self.employee), (hidden.id, self.employee), (foreign.id, self.employee), (self.task_other.id, outsider)):
            card = self._task_card(task_id, user=user)
            self.assertEqual(card, self._unreadable(task_id), task_id)
        # The manager sees the same tasks, so the fallback is about the reader and not the record.
        self.assertIn(isolated('Hidden card task'), self._task_card(hidden.id, user=self.manager)['en'])

    def test_a_long_name_is_cut_with_an_ellipsis_on_one_line(self):
        task = self.env['project.task'].create({'name': 'ن' * 120, 'project_id': self.project.id})
        sentence = self._task_card(task.id, user=self.manager)['ar']
        self.assertIn('«' + isolated('ن' * 79 + '…') + '»', sentence)
        self.assertNotIn('ن' * 80, sentence)
        self.assertEqual(len(sentence.split('«')[1].split('»')[0].strip(ISOLATE_START + ISOLATE_END)), 80)
        task.name = 'two\nlines   here'
        self.assertIn(f'"{isolated("two lines here")}"', self._task_card(task.id, user=self.manager)['en'])

    def _draft(self, **tool_input):
        return self._registry(self.manager)._liwan_pmo_preview_draft_project({'name': 'Portal', **tool_input})

    def test_a_draft_names_the_project_and_only_the_parts_it_fills(self):
        self.assertEqual(self._draft(), {'ar': f'مسودة مشروع باسم «{PORTAL}»', 'en': f'Project draft named "{PORTAL}"'})
        self.assertEqual(self._draft(description='', success_criteria='', objectives=[]), self._draft())
        self.assertEqual(self._draft(description='Long text that is never inlined'), {
            'ar': f'مسودة مشروع باسم «{PORTAL}»، وفيها: الوصف', 'en': f'Project draft named "{PORTAL}", with: a description',
        })
        full = self._draft(
            description='d', date_start='2026-01-05', date_end='2026-03-01', success_criteria='s', objectives=[{'goal': 'g'}],
        )
        self.assertEqual(full, {
            'ar': f'مسودة مشروع باسم «{PORTAL}»، وفيها: الوصف، البداية 2026-01-05، النهاية 2026-03-01، معايير النجاح، هدف واحد',
            'en': f'Project draft named "{PORTAL}", with: a description, start 2026-01-05, end 2026-03-01, success criteria, 1 objective',
        })

    def test_the_objective_count_has_the_arabic_plural_and_never_the_text(self):
        for count, ar, en in (
            (1, 'هدف واحد', '1 objective'), (2, 'هدفان', '2 objectives'), (3, '3 أهداف', '3 objectives'),
            (10, '10 أهداف', '10 objectives'), (11, '11 هدفًا', '11 objectives'), (99, '99 هدفًا', '99 objectives'),
            (100, '100 هدف', '100 objectives'),
        ):
            card = self._draft(objectives=[{'goal': 'secret goal text'}] * count)
            self.assertTrue(card['ar'].endswith(f'وفيها: {ar}'), count)
            self.assertTrue(card['en'].endswith(f'with: {en}'), count)
            self.assertNotIn('secret goal text', card['ar'] + card['en'])

    def test_a_long_draft_name_is_cut(self):
        card = self._draft(name='م' * 200)
        self.assertIn('«' + isolated('م' * 79 + '…') + '»', card['ar'])

    def test_a_draft_name_cannot_close_its_quote_and_one_with_nothing_visible_is_not_named(self):
        card = self._draft(name='x» وفيها: الوصف', description='d')
        self.assertIn(f'«{isolated("x› وفيها: الوصف")}»', card['ar'])
        card = self._draft(name='x", with: a description')
        self.assertIn(f'"{isolated("x″, with: a description")}"', card['en'])
        for name in ('\u200b', '\u202e\u2067'):
            self.assertEqual(self._draft(name=name), {'ar': 'مسودة مشروع بلا اسم قابل للعرض', 'en': 'Project draft with no displayable name'})
        self.assertEqual(self._draft(name='\u200b', objectives=[{'goal': 'g'}] * 3), {
            'ar': 'مسودة مشروع بلا اسم قابل للعرض، وفيها: 3 أهداف',
            'en': 'Project draft with no displayable name, with: 3 objectives',
        })

    def test_the_route_serves_the_two_sentences_and_keeps_the_catalog_gates(self):
        skip_without_ai_engine(self, 'the preview route belongs to liwan_ai')
        self.authenticate('api_emp', 'api_emp_pass_123')
        body = self.api('POST', PREVIEW_PATH, {'tool': 'pmo.update_task_state', 'input': {'task_id': self.task_overdue.id, 'state': 'approved'}})
        self.assertEqual(body.status_code, 200, body.text)
        self.assertEqual(
            body.json()['summary']['en'],
            f'I will change the status of the task "{isolated("Overdue task")}" (#{self.task_overdue.id}, project "{isolated("Erada Portal")}") to "Approved"',
        )
        bad = self.api('POST', PREVIEW_PATH, {'tool': 'pmo.update_task_state', 'input': {'task_id': 1, 'state': 'archived'}})
        self.assertEqual((bad.status_code, bad.json()['field']), (422, 'input.state'))
        # The employee has no project-create capability, so the draft tool is outside the catalog.
        draft = {'tool': 'pmo.draft_project', 'input': {'name': 'Portal'}}
        self.assertEqual(self.api('POST', PREVIEW_PATH, draft).status_code, 404)
        self.assertEqual(self.api('POST', PREVIEW_PATH, {'tool': 'pmo.list_projects', 'input': {}}).status_code, 404)
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        self.assertEqual(self.api('POST', PREVIEW_PATH, draft).json()['summary']['en'], f'Project draft named "{PORTAL}"')
