# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.models.ai_tool_registry import (
    ISOLATE_END,
    ISOLATE_START,
    PREVIEW_TEXT_LIMIT,
)
from odoo.addons.liwan_api.tests.common import skip_without_ai_engine
from odoo.addons.liwan_tasks.tests.common import LiwanTasksCase

PREVIEW_PATH = '/api/v1/ai/tools/preview'
WRITE_TOOLS = {'tasks.create_task': 'tasks.tasks.create', 'tasks.complete_task': 'tasks.tasks.write'}


def isolated(text):
    """``text`` as a sentence quotes it: wrapped in the isolate marks."""
    return f'{ISOLATE_START}{text}{ISOLATE_END}'


@tagged('post_install', '-at_install', 'liwan')
class TestTasksAiPreview(LiwanTasksCase):
    """The two write tools of the tasks agent and their confirmation sentences, built with the caller's own environment."""

    def _registry(self, user=None):
        return self.env['liwan.ai.tool.registry'].with_user(user or self.alice)

    def _create_card(self, **tool_input):
        return self._registry()._liwan_tasks_preview_create_task(tool_input)

    def _complete_card(self, task_id, user=None):
        return self._registry(user)._liwan_tasks_preview_complete_task({'task_id': task_id})

    def _number_only(self, task_id):
        return {
            'ar': f'سأنهي المهمة رقم {task_id} وتصبح منجزة (تعذّر عرض اسمها)',
            'en': f'I will mark task #{task_id} as done (its name could not be shown)',
        }

    def test_a_new_task_is_shown_with_its_name_and_its_deadline_when_given(self):
        self.assertEqual(self._create_card(name='Call the bank'), {
            'ar': f'سأنشئ مهمة شخصية باسم «{isolated("Call the bank")}»',
            'en': f'I will create a personal task named "{isolated("Call the bank")}"',
        })
        self.assertEqual(self._create_card(name='Call the bank', date_deadline='2027-01-05'), {
            'ar': f'سأنشئ مهمة شخصية باسم «{isolated("Call the bank")}»، موعدها {isolated("2027-01-05")}',
            'en': f'I will create a personal task named "{isolated("Call the bank")}", due {isolated("2027-01-05")}',
        })

    def test_the_card_shows_every_input_of_a_new_task_and_the_whole_of_the_longest_name(self):
        tool = self._registry()._liwan_ai_tool_map()['tasks.create_task']
        properties = tool['input_schema']['properties']
        self.assertEqual(set(properties), {'name', 'date_deadline'})
        self.assertEqual(tool['input_map'], {'body': {'name': '$name', 'date_deadline': '$date_deadline'}})
        longest = 'ن' * PREVIEW_TEXT_LIMIT
        self.assertIn(f'«{isolated(longest)}»', self._create_card(name=longest)['ar'])
        with self.assertRaises(ApiError):
            self._create_card(name=f'{longest}ن')

    def test_a_new_name_is_cleaned_and_one_with_nothing_visible_is_not_named(self):
        card = self._create_card(name='x»\n\u202e", due\u200b today')
        self.assertIn(f'«{isolated("x› ″, due today")}»', card['ar'])
        self.assertIn(f'"{isolated("x› ″, due today")}"', card['en'])
        self.assertEqual(self._create_card(name='\u200b\u202e', date_deadline='2027-01-05'), {
            'ar': f'سأنشئ مهمة شخصية بلا اسم قابل للعرض، موعدها {isolated("2027-01-05")}',
            'en': f'I will create a personal task with no displayable name, due {isolated("2027-01-05")}',
        })

    def test_no_card_for_a_new_task_the_route_refuses(self):
        for tool_input, field in (
            ({'name': '   '}, 'name'),
            ({'name': 'Call the bank', 'date_deadline': '2027-02-31'}, 'date_deadline'),
        ):
            with self.assertRaises(ApiError, msg=tool_input) as refused:
                self._create_card(**tool_input)
            self.assertEqual((refused.exception.status, refused.exception.field), (422, field))

    def test_the_schema_leaves_room_for_the_token_that_stands_for_an_email(self):
        tool = self._registry()._liwan_ai_tool_map()['tasks.create_task']
        tokenized = f'Send the offer to [email:{"A" * 60}]'
        self.assertLessEqual(len(tokenized), tool['input_schema']['properties']['name']['maxLength'])
        self.assertGreater(len(tokenized), PREVIEW_TEXT_LIMIT)

    def test_no_card_to_complete_a_closed_or_archived_task(self):
        service = self.env['liwan.my.task.service'].with_user(self.alice)
        done = self.make_personal_task(self.alice, name='Already done')
        service._transition(done, 'done')
        cancelled = self.make_personal_task(self.alice, name='Cancelled one')
        service._transition(cancelled, 'cancel')
        archived = self.make_personal_task(self.alice, name='Archived one')
        service._transition(archived, 'done')
        service._archive(archived, archive=True)
        for task in (done, cancelled, archived):
            with self.assertRaises(ApiError, msg=task.name) as refused:
                self._complete_card(task.id)
            self.assertEqual((refused.exception.status, refused.exception.field), (422, 'task_id'))

    def test_a_completed_task_is_named_by_what_the_caller_reads(self):
        task = self.make_personal_task(self.alice, name='Call the bank')
        self.assertEqual(self._complete_card(task.id), {
            'ar': f'سأنهي المهمة «{isolated("Call the bank")}» (رقم {task.id}) وتصبح منجزة',
            'en': f'I will mark the task "{isolated("Call the bank")}" (#{task.id}) as done',
        })

    def test_a_long_or_unsafe_task_name_is_clipped_and_cleaned(self):
        task = self.make_personal_task(self.alice, name='ن' * 120)
        self.assertIn(f'«{isolated("ن" * 79 + "…")}»', self._complete_card(task.id)['ar'])
        task.name = 'a\u200bb\u2066c\nx" as done'
        self.assertIn(f'"{isolated("abc x″ as done")}"', self._complete_card(task.id)['en'])
        task.name = '\u200b\u202e'
        self.assertEqual(self._complete_card(task.id), self._number_only(task.id))

    def test_a_missing_hidden_foreign_or_project_task_gets_the_same_number_only_sentence(self):
        hidden = self.make_personal_task(self.bob, name='Hidden card task')
        foreign = self.make_personal_task(self.other_company_user, name='Foreign card task')
        # Alice belongs to the other company and is assigned its task, so only her current company keeps it from her.
        self.alice.write({'company_ids': [(4, self.other_company.id)]})
        foreign.with_user(self.env.user).write({'user_ids': [(4, self.alice.id)]})
        project = self.env['project.project'].create({'name': 'Card project'})
        in_project = self.env['project.task'].create({
            'name': 'Project card task', 'project_id': project.id, 'user_ids': [(4, self.alice.id)],
        })
        for task_id in (hidden.id, foreign.id, in_project.id, in_project.id + 10_000, 2 ** 40):
            self.assertEqual(self._complete_card(task_id), self._number_only(task_id), task_id)
        # Bob reads his own task, so the fallback is about the reader and not the record.
        self.assertIn(isolated('Hidden card task'), self._complete_card(hidden.id, user=self.bob)['en'])

    def test_the_routes_accept_what_the_tools_send(self):
        self.authenticate('tasks_alice', 'tasks_alice_pass_123')
        created = self.api('POST', '/api/v1/my-tasks', {'name': 'Call the bank', 'date_deadline': '2027-01-05'})
        self.assertEqual(created.status_code, 200, created.text)
        body = created.json()
        self.assertEqual((body['name'], body['state'], body['date_deadline'][:10]), ('Call the bank', 'open', '2027-01-05'))
        done = self.api('POST', f"/api/v1/my-tasks/{body['id']}/done")
        self.assertEqual((done.status_code, done.json()['state']), (200, 'done'), done.text)

    def test_each_tool_is_offered_only_with_the_capability_of_its_route(self):
        skip_without_ai_engine(self, 'the catalog and the preview route belong to liwan_ai')
        task = self.make_personal_task(self.alice, name='Call the bank')
        inputs = {'tasks.create_task': {'name': 'Call the bank'}, 'tasks.complete_task': {'task_id': task.id}}
        access = type(self.env['liwan.access.service'])
        original = access._liwan_has_capability
        denied = set()
        self.patch(access, '_liwan_has_capability', lambda model, user, key, record=None, company=None: (
            key not in denied and original(model, user, key, record=record, company=company)))
        self.authenticate('tasks_alice', 'tasks_alice_pass_123')
        for withheld in (None, *WRITE_TOOLS):
            denied.clear()
            denied.update({WRITE_TOOLS[withheld]} if withheld else ())
            offered = {item['name'] for item in self.api('GET', '/api/v1/ai/tools').json()['items']}
            self.assertEqual(offered & set(WRITE_TOOLS), set(WRITE_TOOLS) - {withheld}, withheld)
            for name, tool_input in inputs.items():
                response = self.api('POST', PREVIEW_PATH, {'tool': name, 'input': tool_input})
                self.assertEqual(response.status_code, 404 if name == withheld else 200, response.text)
