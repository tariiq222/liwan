# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Daily QA exploration: what every account must get on every page, which names reach the prompt, and the workflow steps
around the browser run. The browser side is apps/web/app/__tests__/dailyQaRunner.test.ts."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import daily_qa

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / '.github/workflows/daily-qa.yml').read_text(encoding='utf-8')
AREAS = {item['id']: item for item in daily_qa.load_manifest()['areas']}


def planned() -> list[dict]:
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / 'plan.json'
        daily_qa.main(['plan', '--out', str(out)])
        return json.loads(out.read_text(encoding='utf-8'))['cases']


class AccessTest(unittest.TestCase):
    def test_every_page_says_what_every_listed_account_gets(self):
        never_opened = []
        for area_id, area in AREAS.items():
            for page, verdicts in area['pages'].items():
                self.assertEqual(set(verdicts), set(area['accounts']), (area_id, page))
                for account, verdict in verdicts.items():
                    self.assertTrue(verdict in ('open', 'deny', 'locked') or verdict.startswith('/'), (area_id, page, account))
                if set(verdicts.values()) == {'deny'}:
                    never_opened.append((area_id, page))
                    self.assertTrue(any(page in note for note in area['blocked']), f'{page} is never opened and not reported')
            home = next(iter(area['pages']))
            self.assertNotEqual(area['pages'][home][area['accounts'][0]], 'deny', area_id)
        self.assertEqual(never_opened, [('operations', '/settings/apps/operations/processes')])

    def test_the_plan_carries_each_account_its_expectations(self):
        for case in planned():
            area = AREAS[case['area']]
            self.assertEqual(case['access'], {page: area['pages'][page][case['account']] for page in area['pages']})

    def test_the_inbox_to_crm_pages_are_opened_by_the_account_holding_both(self):
        area = AREAS['inbox_crm']
        self.assertEqual(area['accounts'][0], 'inbox_crm_agent')
        opened = {case['steps'][0]['path'] for case in planned()
                  if case['area'] == 'inbox_crm' and case['account'] == 'inbox_crm_agent' and case['steps'][0]['do'] == 'goto'}
        self.assertEqual(opened, {'/inbox', '/crm'})

    def test_the_checked_in_cases_also_expect_refusals(self):
        refused = [case for case in planned()
                   for step in case['steps'] if step['do'] == 'goto' and case['access'][step['path']] == 'deny']
        self.assertTrue(refused)


class PromptNamesTest(unittest.TestCase):
    def offered(self, area_id: str) -> list[str]:
        return daily_qa.allowed_names(AREAS[area_id])[:daily_qa.NAMES_PER_AREA]

    def test_the_actions_of_a_domain_reach_the_prompt(self):
        for area_id in ('inbox_crm', 'inbox'):
            self.assertIn('إنشاء فرصة من المحادثة', self.offered(area_id), area_id)
        for area_id in ('inbox_crm', 'crm'):
            self.assertIn('فرصة جديدة', self.offered(area_id), area_id)

    def test_shared_actions_and_the_area_labels_keep_their_room(self):
        for area_id in AREAS:
            offered = self.offered(area_id)
            self.assertLessEqual({'حفظ', 'إلغاء', 'تأكيد'}, set(offered), area_id)
            self.assertGreaterEqual(sum(daily_qa.name_rank(name)[0] == 2 for name in offered), 40, area_id)

    def test_ordering_keeps_the_closed_set_whole_and_without_repeats(self):
        for area_id, area in AREAS.items():
            names = daily_qa.allowed_names(area)
            every = set().union(*(daily_qa.locale_names(namespace, ROOT) for namespace in area['locales']))
            self.assertEqual((len(names), set(names)), (len(every), every), area_id)


class WorkflowStepsTest(unittest.TestCase):
    def step(self, name: str) -> str:
        return WORKFLOW.split(f'- name: {name}\n', 1)[1].split('\n      - ', 1)[0]

    def test_a_cancelled_run_opens_no_issue(self):
        self.assertIn('if: ${{ !cancelled() }}', self.step('Open one issue per new confirmed failure'))

    def test_no_screenshot_is_taken_or_uploaded(self):
        spec = (ROOT / 'apps/web/e2e/daily/explore.qa.ts').read_text(encoding='utf-8')
        runner = (ROOT / 'apps/web/e2e/daily/runner.ts').read_text(encoding='utf-8')
        self.assertNotIn('.screenshot(', spec + runner)
        for trace in ('E2E_QA_SHOTS', 'daily-qa-screenshots'):
            self.assertNotIn(trace, WORKFLOW)

    def test_an_exploration_missing_a_result_is_incomplete_not_a_failure(self):
        self.assertIn('explored=skipped', WORKFLOW)
        self.assertNotIn('explored=failure', WORKFLOW)

    def test_the_web_unit_job_installs_the_browser_its_tests_drive(self):
        job = WORKFLOW.split('\n  web-unit:\n', 1)[1].split('\n  rtl:\n', 1)[0]
        self.assertIn("playwright: 'true'", job)


if __name__ == '__main__':
    unittest.main()
