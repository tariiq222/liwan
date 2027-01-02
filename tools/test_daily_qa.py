# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The daily QA run: its scope, what of the model's answer may run, the subscription-only call and what gets published."""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import daily_qa
import daily_qa_report

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / '.github/workflows/daily-qa.yml').read_text(encoding='utf-8')
AREAS = daily_qa.load_manifest()['areas']
TOKEN = 'sk-ant-oat01-unit-test-token'
MODEL = daily_qa.MODEL


def area(area_id):
    return next(item for item in AREAS if item['id'] == area_id)


# A current crm register row that is neither automated nor sensitive.
CRM_ROW = next(key for key, row in daily_qa.current_rows().items()
               if row['area'] == 'crm' and row['status'] not in daily_qa.AUTOMATED_STATUSES
               and not daily_qa_report.looks_sensitive(row['title'], row['expected']))


def crm_case(**changes):
    name = daily_qa.allowed_names(area('crm'))[0]
    return {'area': 'crm', 'requirement': CRM_ROW, 'account': 'crm_manager',
            'steps': [{'do': 'goto', 'path': '/crm'}, {'do': 'see', 'name': name}], **changes}


def proposal(**changes):
    return {'area': 'crm', 'requirement': CRM_ROW, 'dimension': 'boundary',
            'title_ar': 'اسم فرصة طويل جدًا عند الحفظ', 'why_ar': 'لم يذكر السجل حد طول الاسم', **changes}


class ScopeTest(unittest.TestCase):
    def test_every_free_application_of_the_catalog_has_a_free_area(self):
        catalog = json.loads((ROOT / daily_qa.load_manifest()['catalog']).read_text(encoding='utf-8'))
        core = next(tier for tier in catalog['tiers'] if tier['id'] == 'core')
        base = set(catalog['base_modules']) - {'liwan_core', 'liwan_platform', 'liwan_api'}
        free = {module for item in AREAS if item['kind'] == 'free' for module in item['modules']}
        self.assertEqual(free, set(core['modules']) | base)

    def test_the_catalog_is_the_only_platform_composition(self):
        solutions = sorted(path.name for path in (ROOT / 'deploy/catalog/solutions').glob('*.json'))
        self.assertEqual(solutions, [Path(daily_qa.load_manifest()['catalog']).name])

    def test_inbox_and_crm_are_separately_enabled_priorities(self):
        catalog = json.loads((ROOT / daily_qa.load_manifest()['catalog']).read_text(encoding='utf-8'))
        sold = {module for tier in catalog['tiers'] if tier.get('sellable') for module in tier['modules']}
        self.assertLessEqual({'liwan_inbox', 'liwan_crm'}, sold)
        for area_id in ('inbox', 'crm', 'inbox_crm'):
            self.assertEqual(area(area_id)['kind'], 'separate')
        self.assertTrue({'onboarding', 'inbox', 'crm', 'inbox_crm'} <= {item['id'] for item in AREAS})

    def test_modules_include_bridges_and_services_but_no_other_application(self):
        modules = daily_qa.module_areas()
        self.assertEqual(modules['liwan_crm_inbox'], 'inbox_crm')
        self.assertEqual(modules['liwan_customers'], 'platform')
        for module in ('liwan_hr', 'liwan_finance', 'liwan_pmo', 'liwan_appointments'):
            self.assertNotIn(module, modules)

    def test_every_explored_page_exists_and_every_locale_has_names(self):
        pages = ROOT / 'apps/web/app/pages'
        for item in AREAS:
            for page in item['pages']:
                relative = page.strip('/')
                self.assertTrue((pages / f'{relative}.vue').is_file() or (pages / relative / 'index.vue').is_file(), page)
            self.assertTrue(daily_qa.allowed_names(item), item['id'])

    def test_every_register_row_of_an_in_scope_file_is_inventoried_once(self):
        rows, outside = daily_qa.register_rows()
        files = {row['file'] for row in rows}
        total = sum(1 for name in files
                    for _row in daily_qa.parse_register((ROOT / 'e2e/scenarios' / name).read_text(encoding='utf-8')))
        self.assertEqual(len(rows) + outside, total)
        self.assertEqual(len({row['key'] for row in rows}), len(rows), 'duplicate IDs must stay distinct rows')
        for name in ('saas.md', 'inbox.md', 'crm.md', 'chat.md', 'tasks.md', 'meetings.md'):
            self.assertIn(name, files)

    def test_the_focus_moves_to_rows_not_asked_about_yet(self):
        rows, _outside = daily_qa.register_rows()
        history = daily_qa.load_history(None)
        first = [row['key'] for row in daily_qa.focus_rows(rows, history, 'crm')]
        history['asked'] = dict.fromkeys(first, 1)
        second = [row['key'] for row in daily_qa.focus_rows(rows, history, 'crm')]
        self.assertTrue(second)
        self.assertFalse(set(first) & set(second))
        self.assertNotEqual(daily_qa.dimension_of(1, 0), daily_qa.dimension_of(2, 0))


class ValidationTest(unittest.TestCase):
    offered = [CRM_ROW]

    def keep(self, cases=(), proposals=(), history=None):
        return daily_qa.validate({'cases': list(cases), 'proposals': list(proposals)}, self.offered,
                                 history or daily_qa.load_history(None))

    def test_a_well_formed_case_and_proposal_are_kept(self):
        kept = self.keep([crm_case()], [proposal()])
        self.assertEqual((len(kept['cases']), len(kept['proposals'])), (1, 1))

    def test_anything_outside_the_closed_sets_is_rejected(self):
        goto = {'do': 'goto', 'path': '/crm'}
        seen = crm_case()['steps'][1]
        bad = [
            crm_case(steps=[goto, {'do': 'evaluate', 'name': 'x'}]),
            crm_case(steps=[goto, {**seen, 'selector': 'body'}]),
            crm_case(steps=[goto, {'do': 'see', 'name': 'نص من اختراع النموذج'}]),
            crm_case(steps=[{'do': 'goto', 'path': 'https://example.com'}, seen]),
            crm_case(steps=[goto, {'do': 'fill', 'name': seen['name'], 'value': '<script>'}, seen]),
            crm_case(steps=[goto, {'do': 'reload'}]),
            crm_case(steps=[seen, goto]),
            crm_case(account='admin'),
            crm_case(requirement='crm.md#CRM-99'),
        ]
        for case in bad:
            self.assertEqual(self.keep([case])['cases'], [], case)

    def test_model_prose_with_links_mentions_or_tokens_is_dropped(self):
        for text in ('انظر https://example.com الآن', 'نبّه @someone على الخلل', f'الرمز {TOKEN}', 'english only'):
            self.assertEqual(self.keep(proposals=[proposal(title_ar=text)])['proposals'], [], text)

    def test_a_case_and_a_proposal_seen_before_are_not_repeated(self):
        first = self.keep([crm_case()], [proposal()])
        history = {'cases': [first['cases'][0]['fingerprint']], 'proposals': first['proposals'][0]['fingerprints'], 'asked': {}}
        again = self.keep([crm_case()], [proposal(title_ar='صياغة مختلفة لنفس الفكرة')], history)
        self.assertEqual((again['cases'], again['proposals']), ([], []))

    def test_the_checked_in_cases_cover_every_page(self):
        cases = daily_qa.smoke_cases()
        for item in AREAS:
            visited = {step['path'] for case in cases if item['id'] in (case['area'], *case['also'])
                       for step in case['steps'] if 'path' in step}
            self.assertEqual(visited, set(item['pages']))


class SubscriptionTest(unittest.TestCase):
    def fake_claude(self, init=None, result=None, extra=()):
        """A stand-in `claude` that records the environment it received."""
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [path.unlink() for path in folder.iterdir()] and folder.rmdir())
        events = [{'type': 'system', 'subtype': 'init', 'apiKeySource': 'none', 'tools': ['StructuredOutput'],
                   'mcp_servers': [], 'claude_code_version': '2.1.358', **(init or {})}, *extra,
                  {'type': 'result', 'is_error': False, 'modelUsage': {MODEL: {}},
                   'structured_output': {'cases': [], 'proposals': []}, **(result or {})}]
        (folder / 'events').write_text('\n'.join(map(json.dumps, events)), encoding='utf-8')
        script = folder / 'claude'
        script.write_text(textwrap.dedent(f"""\
            #!{sys.executable}
            import json, os, pathlib, sys
            folder = pathlib.Path({str(folder)!r})
            if sys.argv[1] == 'auth':
                print(json.dumps({{'loggedIn': True, 'authMethod': 'oauth_token', 'apiProvider': 'firstParty',
                                   'email': 'owner@example.test'}}))
            else:
                (folder / 'seen').write_text(json.dumps({{'env': dict(os.environ), 'argv': sys.argv}}))
                print((folder / 'events').read_text())
            """), encoding='utf-8')
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        return script

    def ask(self, script, token=TOKEN):
        return daily_qa.ask_claude(str(script), 'prompt', {}, token)

    def test_only_the_subscription_token_reaches_the_model_process(self):
        script = self.fake_claude()
        paid = {'ANTHROPIC_API_KEY': 'sk-ant-api03-paid', 'ANTHROPIC_AUTH_TOKEN': 'x', 'ANTHROPIC_BASE_URL': 'x',
                'CLAUDE_CODE_USE_BEDROCK': '1', 'AWS_SECRET_ACCESS_KEY': 'x', 'GH_TOKEN': 'x'}
        with mock.patch.dict(os.environ, paid):
            output, evidence = self.ask(script)
        seen = json.loads((script.parent / 'seen').read_text(encoding='utf-8'))
        self.assertFalse(set(paid) & set(seen['env']))
        self.assertEqual(seen['env']['CLAUDE_CODE_OAUTH_TOKEN'], TOKEN)
        self.assertEqual(seen['argv'][seen['argv'].index('--tools') + 1], '')
        self.assertNotIn('--fallback-model', seen['argv'])
        self.assertEqual(output, {'cases': [], 'proposals': []})
        self.assertEqual((evidence['success'], evidence['auth_method'], evidence['api_key_source'], evidence['models_used']),
                         (True, 'oauth_token', 'none', [MODEL]))
        printed = json.dumps(evidence)
        self.assertNotIn(TOKEN, printed)
        self.assertNotIn('example.test', printed)

    def test_a_missing_token_or_an_api_key_never_starts_the_model(self):
        script = self.fake_claude()
        self.assertEqual(self.ask(script, '')[1]['reason'], 'missing_token')
        self.assertEqual(self.ask(script, 'sk-ant-api03-paid')[1]['reason'], 'not_oauth_token')
        self.assertFalse((script.parent / 'seen').exists())

    def test_anything_but_a_clean_subscription_answer_is_discarded(self):
        rate = {'type': 'rate_limit_event', 'rate_limit_info': {'status': 'allowed', 'isUsingOverage': True}}
        expected = [
            ({'init': {'apiKeySource': 'ANTHROPIC_API_KEY'}}, 'unexpected_auth_source'),
            ({'init': {'tools': ['Bash']}}, 'unexpected_tools'),
            ({'extra': [rate]}, 'overage'),
            ({'result': {'is_error': True, 'api_error_status': 401}}, 'auth_failed'),
            ({'result': {'is_error': True, 'api_error_status': 429}}, 'usage_limit'),
            ({'result': {'modelUsage': {'other-model': {}}}}, 'model_mismatch'),
            ({'result': {'structured_output': None}}, 'invalid_output'),
        ]
        for changes, reason in expected:
            output, evidence = self.ask(self.fake_claude(**changes))
            self.assertEqual((output, evidence['reason'], evidence['success']), (None, reason, False))


ODOO_LOG = """\
2027-01-01 02:00:00,000 7 INFO db odoo.addons.liwan_crm.tests.test_leads: Starting TestLeads.test_create ...
2027-01-01 02:00:01,000 7 INFO db odoo.addons.liwan_crm.tests.test_leads: Starting TestLeads.test_limit ...
2027-01-01 02:00:02,000 7 ERROR db odoo.addons.liwan_crm.tests.test_leads: FAIL: TestLeads.test_limit
2027-01-01 02:00:03,000 7 INFO db odoo.addons.liwan_inbox.tests.test_access: Starting TestAccess.test_other_user ...
2027-01-01 02:00:04,000 7 ERROR db odoo.addons.liwan_inbox.tests.test_access: ERROR: TestAccess.test_other_user
"""


def finding(mark, **changes):
    return {'fingerprint': mark * 16, 'area': 'crm', 'kind': 'odoo', 'screen': daily_qa_report.SCREEN,
            'evidence': {'file': 'odoo-addons/liwan_crm/tests/test_leads.py', 'test': 'TestLeads.test_limit',
                         'scenarios': ['CRM-01']}, **changes}


class FakeGh:
    """`gh issue list` and `gh issue create` over an in-memory repository."""

    def __init__(self, open_issues=(), fail_after=None):
        self.calls, self.fail_after = [], fail_after
        self.issues = [self.issue(f'<!-- qa-daily:{mark * 16} -->', number, author)
                       for number, (mark, author) in enumerate(open_issues, 1)]

    def issue(self, body, number, author='app/github-actions'):
        return {'body': body, 'url': f'https://github.test/issues/{number}', 'author': {'login': author}}

    def __call__(self, *args):
        self.calls.append(args)
        if args[:2] == ('issue', 'list'):
            return json.dumps(self.issues)
        if self.fail_after is not None and sum(call[:2] == ('issue', 'create') for call in self.calls) > self.fail_after:
            raise subprocess.CalledProcessError(1, 'gh')
        self.issues.append(self.issue(args[args.index('--body') + 1], len(self.issues) + 1))
        return self.issues[-1]['url'] + '\n'


class ReportTest(unittest.TestCase):
    def test_team_console_and_platform_center_evidence(self):
        self.assertTrue(daily_qa_report.valid('file', 'vendor/web-layer/test/example.test.ts'))
        stage = {'kind': 'odoo', 'source': 'odoo-1'}
        test = {'module': 'liwan_platform_center', 'file': 'test_platform_subject.py', 'name': 'TestSubject.test_read'}
        self.assertEqual(daily_qa_report.area_of(stage, test, AREAS, {}), 'onboarding')
        record = daily_qa_report.screen_test(stage, {**test, 'status': 'fail'}, AREAS, {}, ROOT)
        self.assertEqual(record, {'status': 'fail', 'area': 'onboarding', 'sensitive': True},
                         'the whole onboarding area is withheld')

    def result(self, source, kind, tests=(), outcome='success'):
        return {'source': source, 'kind': kind, 'outcome': outcome, 'tests': list(tests)}

    def build(self, results, expected, discovery=None):
        discovery = discovery or {'evidence': {'success': True, 'reason': 'ok'}}
        return daily_qa_report.build_report(results, expected, discovery, daily_qa.load_history(None), 1)

    def test_outcomes_are_read_from_each_runner(self):
        odoo = {test['name']: test['status'] for test in daily_qa_report.odoo_tests([ODOO_LOG])}
        self.assertEqual(odoo, {'TestLeads.test_create': 'pass', 'TestLeads.test_limit': 'fail', 'TestAccess.test_other_user': 'fail'})
        suite = {'suites': [{'suites': [{'specs': [
            {'file': 'crm.spec.ts', 'title': 'a', 'tests': [{'status': 'unexpected'}]},
            {'file': 'crm.spec.ts', 'title': 'b', 'tests': [{'status': 'flaky'}]}]}]}]}
        self.assertEqual([t['status'] for t in daily_qa_report.playwright_tests(suite, '')], ['fail', 'flaky'])
        vitest = {'testResults': [{'name': f'{ROOT}/apps/web/x.test.ts', 'status': 'passed',
                                   'assertionResults': [{'fullName': 'x', 'status': 'passed'}]}]}
        self.assertEqual(daily_qa_report.vitest_tests(vitest)[0]['file'], 'apps/web/x.test.ts')

    def test_a_security_looking_failure_is_counted_but_never_published_as_an_issue(self):
        built = self.build([self.result('odoo-1', 'odoo', daily_qa_report.odoo_tests([ODOO_LOG]), 'failure')], ['odoo-1'])
        self.assertEqual([f['evidence']['test'] for f in built['findings']], ['TestLeads.test_limit'])
        self.assertEqual(built['publish'], built['findings'])
        self.assertIn('- 1 إخفاق قد يمس الأمان', built['summary'])
        self.assertNotIn('test_other_user', built['summary'])
        self.assertIn('test_limit', built['summary'])
        self.assertTrue(built['failed'])

    def odoo_fail(self, module, file, name):
        return {'module': module, 'file': file, 'name': name, 'status': 'fail'}

    def test_security_terms_in_any_original_string_withhold_the_failure(self):
        long = 'TestChat.test_' + 'x' * 200 + '_denied_after_revocation'
        cases = [
            ('liwan_chat', 'test_chat_security.py',
             'TestChatSecurity.test_attachment_download_denied_for_non_member_and_after_revocation'),
            ('liwan_chat', 'test_chat_security.py', 'TestChatSecurity.test_read_rejects_foreign_message'),
            ('liwan_chat', 'test_chat_security.py', 'TestChat.test_send'),
            ('liwan_chat', 'test_chat.py', 'TestChatNonMember.test_send'),
            ('liwan_chat', 'test_chat.py', long),
        ]
        tests = [self.odoo_fail(*case) for case in cases]
        built = self.build([self.result('odoo-1', 'odoo', tests, 'failure')], ['odoo-1'])
        self.assertEqual((built['findings'], built['publish'], built['failed']), ([], [], True))
        self.assertIn(f'- {len(cases)} إخفاق قد يمس الأمان', built['summary'])
        self.assertNotIn('مصادر لم تكتمل\n- `odoo-1`: تعذّر', built['summary'])
        public = built['summary'] + built['coverage'] + json.dumps(built['history'])
        for _module, _file, name in cases:
            self.assertNotIn(name.split('.')[1], public)
        for title in ('رَفْضُ وصول غير الأعضاء', 'أمان المحادثة', 'مستخدم آخر', 'suite › Access denied'):
            self.assertTrue(daily_qa_report.looks_sensitive(title), title)
        self.assertFalse(daily_qa_report.looks_sensitive('liwan_crm', 'test_leads.py', 'TestLeads.test_limit'))

    def test_the_collected_results_carry_no_sensitive_title(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        spec = {'file': 'chat.spec.ts', 'title': 'CHAT-01 hunter2 reply', 'tests': [{'status': 'unexpected'}]}
        report = {'suites': [{'title': 'chat.spec.ts', 'suites': [{'title': 'revoked member', 'specs': [spec]}]}]}
        (folder / 'report.json').write_text(json.dumps(report), encoding='utf-8')
        collected = daily_qa_report.collect('web-1', 'playwright', 'failure', folder)
        written = json.dumps(collected)
        for private in ('hunter2', 'revoked', 'chat.spec', 'CHAT-01', daily_qa_report.cite('CHAT-01')):
            self.assertNotIn(private, written)
        self.assertEqual((collected['tests'], collected['counted']), ([], [{'area': 'chat', 'status': 'fail', 'count': 1}]))
        built = self.build([collected], ['web-1'])
        self.assertEqual((built['failed'], built['findings'], built['publish']), (True, [], []))

        case = {'id': 'smoke-access-1', 'area': 'access', 'source': 'smoke', 'requirement': None, 'account': 'admin',
                'reason': 'http_500', 'path': '/settings/team/roles', 'fingerprint': 'f', 'status': 'fail'}
        (folder / 'results.jsonl').write_text(json.dumps(case), encoding='utf-8')
        explored = daily_qa_report.collect('explore', 'explore', 'success', folder / 'results.jsonl')
        for private in ('smoke-access-1', '/settings/team/roles', 'admin', 'http_500'):
            self.assertNotIn(private, json.dumps(explored))
        self.assertEqual(explored['counted'], [{'area': 'access', 'status': 'fail', 'count': 1}])

    def test_a_restricted_account_never_replaces_what_an_unrestricted_one_saw(self):
        def case(area_id, path, account, status='fail'):
            return {'id': account, 'area': area_id, 'account': account, 'reason': 'http_500', 'path': path,
                    'requirement': None, 'fingerprint': account, 'status': status, 'source': 'smoke'}

        pages = [('chat', '/chat', 'admin'), ('operations', '/operations', 'admin'), ('crm', '/crm', 'crm_manager'),
                 ('tasks', '/my-tasks', 'reader')]
        for area_id, path, primary in pages:
            self.assertIn(path, area(area_id)['pages'])
            for accounts in ((primary, 'no_roles'), ('no_roles', primary)):
                built = self.build([self.result('explore', 'explore', [case(area_id, path, a) for a in accounts])],
                                   ['explore'])
                self.assertEqual([f['evidence'] for f in built['publish']],
                                 [{'reason': 'http_500', 'account': primary, 'path': path}], (path, accounts))
        only_limited = self.build([self.result('explore', 'explore', [case('chat', '/chat', 'reader')])], ['explore'])
        self.assertEqual(only_limited['publish'], [])
        self.assertTrue(only_limited['failed'])

    def test_a_queued_finding_is_screened_again(self):
        stale = finding('a')
        del stale['screen']
        queued = [stale, finding('b', evidence={'file': 'odoo-addons/liwan_chat/tests/test_chat_security.py'}),
                  finding('c', area='access'), finding('d', kind='discovery', evidence={'reason': 'timeout'}),
                  finding('e')]
        built = daily_qa_report.build_report([], [], {'evidence': {'success': True}}, daily_qa.load_history(None), 2,
                                             backlog=queued)
        self.assertEqual([f['fingerprint'][0] for f in built['publish']], ['e'])
        gh = FakeGh()
        daily_qa_report.file_issues(queued[:4], 'u', {}, gh)
        self.assertEqual(gh.calls, [])

    def test_success_without_executed_evidence_is_incomplete_and_opens_nothing(self):
        skipped = [self.odoo_fail('liwan_crm', 'test_leads.py', 'TestLeads.test_limit') | {'status': 'skip'}]
        for kind, tests in (('odoo', []), ('odoo', skipped), ('playwright', []), ('vitest', []), ('explore', [])):
            built = self.build([self.result('source-1', kind, tests)], ['source-1'])
            self.assertTrue(built['failed'], kind)
            self.assertIn('لم يُنفَّذ أي اختبار', built['summary'])
            self.assertEqual((built['findings'], built['publish']), ([], []), kind)
        stage = self.build([self.result('rtl-1', 'stage')], ['rtl-1'])
        self.assertFalse(stage['failed'])

    def test_skipped_cancelled_and_setup_failures_are_not_product_defects(self):
        for kind, outcome in (('stage', 'skipped'), ('stage', 'cancelled'), ('vitest', 'failure'), ('odoo', 'failure'),
                              ('explore', 'failure')):
            built = self.build([self.result('control-plane', kind, outcome=outcome)], ['control-plane'])
            self.assertEqual((built['failed'], built['findings']), (True, []), (kind, outcome))
            self.assertIn('مصادر لم تكتمل', built['summary'])

    def test_a_blocked_exploration_is_never_green(self):
        cases = [{'id': f'smoke-{i}', 'area': 'crm', 'account': 'crm_manager', 'reason': 'sign_in', 'path': '/login',
                  'requirement': None, 'fingerprint': str(i), 'status': 'blocked', 'source': 'smoke'} for i in range(3)]
        passed = {**cases[0], 'status': 'pass', 'reason': 'ok', 'path': '/crm'}
        for tests in (cases, [passed, cases[1]]):
            built = self.build([self.result('explore', 'explore', tests)], ['explore'])
            self.assertEqual((built['failed'], built['findings']), (True, []))
            self.assertIn('محجوبة', built['summary'])
            self.assertNotIn('🟢', built['summary'])
        self.assertFalse(self.build([self.result('explore', 'explore', [passed])], ['explore'])['failed'])

    def test_a_register_row_is_proven_only_by_the_file_it_names(self):
        path = 'apps/web/app/assets/css/__tests__/tokens.test.ts'
        row = {'id': 'SAAS-999', 'key': 'x', 'area': 'crm', 'title': 'Contrast', 'status': 'planned',
               'text': f'pinned by `{path}`'}
        for file, expected in ((path, 'evidence'), ('packages/ui/tokens.test.ts', 'not_run'), ('tokens.test.ts', 'not_run')):
            index = {daily_qa_report.cite(file): {'pass'}}
            self.assertEqual(daily_qa_report.row_state(row, index, set()), expected, file)
        self.assertIsNone(daily_qa_report.repository_path('__init__.py', ROOT))
        stage = {'kind': 'odoo', 'source': 'odoo-1'}
        test = {'module': 'liwan_crm', 'file': 'test_leads.py', 'name': 'TestLeads.test_limit', 'status': 'pass'}
        record = daily_qa_report.screen_test(stage, test, AREAS, daily_qa.module_areas(), ROOT)
        self.assertIn(daily_qa_report.cite('odoo-addons/liwan_crm/tests/test_leads.py'), record['cites'])
        self.assertNotIn(daily_qa_report.cite('test_leads.py'), record['cites'])

    def test_a_sensitive_row_reads_the_same_passed_or_failed(self):
        row = {'id': 'CHAT-999', 'key': 'x', 'area': 'chat', 'title': 'Revoked member', 'status': 'planned', 'text': 'x'}
        for status in ('pass', 'fail'):
            index = {daily_qa_report.cite('CHAT-999'): {status}}
            self.assertEqual(daily_qa_report.row_state(row, index, set()), 'withheld')

    def test_a_source_that_did_not_report_is_never_a_pass(self):
        built = self.build([], ['odoo-1', 'journeys', 'explore'])
        self.assertTrue(built['failed'])
        self.assertIn('غير مكتمل', built['summary'])
        self.assertNotIn('🟢', built['summary'])
        self.assertIn('لم تُنتج نتائج', built['summary'])

    def test_a_failed_discovery_makes_the_run_incomplete_without_an_issue(self):
        for reason in ('missing_token', 'auth_failed', 'usage_limit'):
            built = self.build([], [], {'evidence': {'success': False, 'reason': reason}})
            self.assertEqual((built['failed'], built['findings'], built['publish']), (True, [], []))
            self.assertIn(reason, built['summary'])
            self.assertTrue(built['summary'].startswith('# فحص ليوان اليومي'))

    def test_row_evidence_comes_only_from_what_ran(self):
        rows, _outside = daily_qa.register_rows()
        row = next(row for row in rows if row['status'] == 'planned')
        self.assertIn(daily_qa_report.row_state(row, {}, set()), ('not_run', 'blocked'))
        plain = {**row, 'area': 'crm', 'title': 'Create a lead', 'text': row['id']}
        index = {daily_qa_report.cite(row['id']): {'pass'}}
        self.assertEqual(daily_qa_report.row_state(plain, index, set()), 'evidence')
        self.assertEqual(daily_qa_report.row_state(row, {}, {row['key']}), 'explored')

    def test_only_a_confirmed_exploratory_failure_becomes_a_finding(self):
        case = {'area': 'crm', 'account': 'crm_manager', 'reason': 'http_500', 'path': '/crm', 'requirement': None, 'fingerprint': 'f'}
        tests = [{**case, 'id': status, 'status': status} for status in ('fail', 'review', 'blocked', 'flaky', 'pass')]
        built = self.build([self.result('explore', 'explore', tests)], ['explore'])
        self.assertEqual([f['kind'] for f in built['findings']], ['explore'])

    def test_the_next_run_asks_about_the_following_rows(self):
        built = self.build([], [], {'evidence': {'success': True}, 'offered': ['crm.md#CRM-01']})
        self.assertEqual(built['history']['asked'], {'crm.md#CRM-01': 1})
        failed = self.build([], [], {'evidence': {'success': False, 'reason': 'timeout'}, 'offered': ['crm.md#CRM-01']})
        self.assertEqual(failed['history']['asked'], {})

    def assert_incomplete_without_issue(self, result):
        built = self.build([result], [result['source']])
        self.assertEqual((built['failed'], built['findings'], built['publish'], built['history']['backlog']),
                         (True, [], [], []), result)
        self.assertIn(f'## مصادر لم تكتمل\n- `{result["source"]}`', built['summary'])
        self.assertNotIn('🟢', built['summary'])
        gh = FakeGh()
        daily_qa_report.file_issues(built['publish'], 'u', {}, gh)
        self.assertEqual(gh.calls, [])

    def test_journeys_that_all_passed_in_a_failed_stage_are_incomplete_and_open_nothing(self):
        passed = {'file': 'apps/web/e2e/board.spec.ts', 'name': 'a', 'status': 'pass'}
        self.assert_incomplete_without_issue(self.result('journeys', 'playwright', [passed], 'failure'))

    def test_a_failure_without_a_specific_test_is_incomplete_and_opens_nothing(self):
        for source in ('rtl-1', 'vendor-admin', 'ai-service', 'workspace-effects'):
            self.assert_incomplete_without_issue(self.result(source, 'stage', outcome='failure'))
        passed = {'file': 'apps/control-plane/test/a.test.ts', 'name': 'a', 'status': 'pass'}
        self.assert_incomplete_without_issue(self.result('control-plane', 'vitest', [passed], 'failure'))
        broken = daily_qa_report.vitest_tests({'testResults': [{'name': 'apps/web/x.test.ts', 'status': 'failed'}]})
        self.assert_incomplete_without_issue(self.result('web-unit', 'vitest', [passed, *broken], 'failure'))
        setup = daily_qa_report.odoo_tests([
            ODOO_LOG.splitlines()[0] + '\n2027-01-01 02:00:02,000 7 ERROR db odoo.addons.liwan_crm.tests.test_more: '
            'ERROR: setUpClass (odoo.addons.liwan_crm.tests.test_more.TestMore)\n'])
        self.assertEqual(sorted(test['status'] for test in setup), ['error', 'pass'])
        self.assert_incomplete_without_issue(self.result('odoo-1', 'odoo', setup, 'failure'))

    def planned(self):
        """Every checked-in case and two model cases of one area, as the discovery artifact plans them."""
        model = [{**crm_case(account=account), 'source': 'ai', 'id': f'ai-{mark}', 'fingerprint': mark}
                 for account, mark in (('crm_manager', 'a' * 16), ('reader', 'b' * 16))]
        model[1]['requirement'] = 'crm.md#CRM-111'
        return [*daily_qa.smoke_cases(), *model], model

    def explore(self, cases, failing):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        lines = []
        for case in cases:
            path = next(step['path'] for step in case['steps'] if 'path' in step)
            outcome = ('fail', 'unexpected_access') if case['id'] == failing else ('pass', 'ok')
            row = {key: case[key] for key in ('id', 'area', 'source', 'requirement', 'account', 'fingerprint')}
            row['also'] = case.get('also', [])
            lines.append(json.dumps(row | {'status': outcome[0], 'reason': outcome[1], 'path': path}))
        (folder / 'results.jsonl').write_text('\n'.join(lines), encoding='utf-8')
        return daily_qa_report.collect('explore', 'explore', 'success', folder / 'results.jsonl')

    def test_no_artifact_says_which_planned_case_failed_with_a_sensitive_reason(self):
        cases, model = self.planned()
        discovery = {'evidence': {'success': True, 'reason': 'ok'}, 'cases': model}
        for area_id in ('access', 'chat', 'crm', 'inbox_crm', 'payments'):
            # A behaviour two areas share counts in both, so cases are compared among those covering the same areas.
            artifacts: dict[tuple, set] = {}
            for case in (case for case in cases if case['area'] == area_id):
                collected = self.explore(cases, case['id'])
                built = self.build([collected], ['explore'], discovery)
                self.assertEqual((built['failed'], built['findings'], built['publish']), (True, [], []))
                artifacts.setdefault(tuple(case.get('also', [])), set()).add(
                    json.dumps([collected, built['summary'], built['coverage'], built['history']]))
            # Whichever of them failed, every byte published is the same, so none can be joined to the plan.
            for covered, written in artifacts.items():
                self.assertEqual(len(written), 1, (area_id, covered))
                published = written.pop()
                self.assertNotIn('unexpected_access', published)
                for case in cases:
                    self.assertNotIn(case['id'], published)
        collected = self.explore(cases, model[1]['id'])
        self.assertEqual(collected['tests'], [])
        self.assertEqual(sum(row['count'] for row in collected['counted']),
                         sum(1 + len(case.get('also', [])) for case in cases))
        self.assertEqual(collected['explored'], [CRM_ROW], 'a limited account names no requirement')
        history = self.build([collected], ['explore'], discovery)['history']
        self.assertEqual(history['cases'], ['a' * 16, 'b' * 16])

    def test_counted_results_keep_blocked_totals_and_module_evidence(self):
        cases, _model = self.planned()
        chat = [case for case in cases if case['area'] == 'chat'][:3]
        rows = [{**case, 'status': 'blocked', 'reason': 'auth_failed', 'path': '/'} for case in chat]
        built = self.build([self.result('explore', 'explore', rows)], ['explore'])
        self.assertIn('3 من 3 (دون تفصيل: 3)', built['summary'])
        self.assertNotIn('auth_failed', built['summary'])
        test = {'module': 'liwan_core', 'file': 'test_a.py', 'name': 'TestA.test_a', 'status': 'pass'}
        collected = daily_qa_report.screened(self.result('odoo-1', 'odoo', [test]), AREAS, daily_qa.module_areas())
        self.assertEqual((collected['tests'], collected['modules']), ([], ['liwan_core']))
        self.assertEqual(daily_qa_report.screened(collected, AREAS, {}), collected)

    def test_no_row_claims_a_pass_in_an_area_with_an_unnamed_failure(self):
        row = {'id': 'CRM-999', 'key': 'x', 'area': 'crm', 'title': 'Create a lead', 'status': 'planned', 'text': 'x'}
        index = {daily_qa_report.cite('CRM-999'): {'pass'}}
        self.assertEqual(daily_qa_report.row_state(row, index, set()), 'evidence')
        self.assertEqual(daily_qa_report.row_state(row, index, set(), unnamed=frozenset({'crm'})), 'withheld')

    def test_titles_and_exception_text_are_never_published(self):
        title = 'crm save hunter2 mail someone@example.test'
        built = self.build([self.result('web-1', 'playwright', [
            {'file': 'apps/web/e2e/board.spec.ts', 'name': 'boundary TypeError: hunter2 at /Users/x', 'status': 'fail'},
            {'file': 'apps/web/e2e/hunter2.spec.ts', 'name': title, 'status': 'fail'}], 'failure')], ['web-1'])
        published = [daily_qa_report.issue_of(f, {}, 'https://example.test/run') for f in built['publish']]
        self.assertEqual(len(published), 1, 'a test whose file is unknown has nowhere to point an issue at')
        for text in (json.dumps(published), json.dumps(built['publish']), built['summary'], json.dumps(built['history'])):
            self.assertNotIn('hunter2', text)
            self.assertNotIn('someone', text)

    def test_an_unpublishable_or_sensitive_finding_never_reaches_gh(self):
        bad = [finding('a', area='access'), finding('b', evidence={'test': 'free text'}),
               finding('c', evidence={'title': 'x'}), finding('d', kind='stage', evidence={'source': 'rtl-1'}),
               finding('e', evidence={'source': 'web-1'})]
        gh = FakeGh()
        daily_qa_report.file_issues(bad, 'https://example.test/run', {}, gh)
        self.assertEqual(gh.calls, [])

    def test_issues_use_existing_labels_and_carry_arabic_reproduction(self):
        gh = FakeGh()
        daily_qa_report.file_issues([finding('a')], 'https://example.test/run', {'crm': 'CRM'}, gh)
        self.assertFalse([call for call in gh.calls if call[0] == 'label' or '--force' in call])
        create = gh.calls[-1]
        labels = [create[i + 1] for i, part in enumerate(create) if part == '--label']
        self.assertEqual(labels, ['bug', 'priority:P2', 'area:quality', 'state:triage'])
        body = create[create.index('--body') + 1]
        for text in ('**خطوات الظهور**', 'npm run test:odoo -- --addons liwan_crm', 'https://example.test/run', 'CRM-01'):
            self.assertIn(text, body)

    def test_open_issues_are_not_repeated_and_only_the_workflow_marker_counts(self):
        gh = FakeGh(open_issues=[('a', 'app/github-actions'), ('b', 'someone')])
        filed = daily_qa_report.file_issues([finding('a'), finding('b')], 'u', {}, gh)
        self.assertEqual([f['fingerprint'][0] for f, _url in filed['existing']], ['a'])
        self.assertEqual([f['fingerprint'][0] for f, _url in filed['created']], ['b'])
        self.assertNotIn('--label', next(call for call in gh.calls if call[1] == 'list'))
        again = daily_qa_report.file_issues([finding('a'), finding('b')], 'u', {}, gh)
        self.assertEqual((len(again['created']), len(again['existing'])), (0, 2))

    def test_failures_over_the_limit_are_reported_and_filed_by_the_next_run(self):
        findings = [finding(mark) for mark in '0123456789ab']
        gh = FakeGh()
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        history = folder / 'history.json'
        daily_qa.write_json(history, {'cases': [], 'backlog': findings})
        (folder / 'summary.md').write_text('report\n', encoding='utf-8')
        filed = daily_qa_report.file_issues(findings, 'u', {}, gh)
        with mock.patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': str(folder / 'step.md')}), mock.patch('builtins.print'):
            daily_qa_report.record_filing(filed, {}, folder / 'findings.json', history)
        backlog = json.loads(history.read_text(encoding='utf-8'))['backlog']
        self.assertEqual([f['fingerprint'][0] for f in backlog], ['a', 'b'])
        for name in ('summary.md', 'step.md'):
            text = (folder / name).read_text(encoding='utf-8')
            self.assertIn('https://github.test/issues/10', text)
            self.assertIn('لم تُفتح بعد', text)
        # The next run keeps them even though they did not fail again.
        built = daily_qa_report.build_report([], [], {'evidence': {'success': True}}, daily_qa.load_history(history), 2,
                                             backlog=backlog)
        self.assertEqual(built['findings'], [])
        self.assertEqual(len(daily_qa_report.file_issues(built['publish'], 'u', {}, gh)['created']), 2)

    def test_a_gh_failure_keeps_the_rest_unfiled(self):
        gh = FakeGh(fail_after=1)
        with mock.patch('sys.stderr'):
            filed = daily_qa_report.file_issues([finding('a'), finding('b'), finding('c')], 'u', {}, gh)
        self.assertTrue(filed['failed'])
        self.assertEqual((len(filed['created']), len(filed['unfiled'])), (1, 2))


class WorkflowTest(unittest.TestCase):
    def jobs(self):
        parts = re.split(r'^  ([a-z][a-z0-9-]*):\n', WORKFLOW.split('\njobs:\n', 1)[1], flags=re.M)
        return dict(zip(parts[1::2], parts[2::2]))

    def test_it_runs_at_five_in_riyadh_or_by_hand_on_main_only(self):
        self.assertIn("cron: '0 2 * * *'", WORKFLOW)
        self.assertIn('workflow_dispatch:', WORKFLOW)
        self.assertNotIn('pull_request', WORKFLOW)
        for name in ('scope', 'report'):
            self.assertIn("github.ref == 'refs/heads/main'", self.jobs()[name])
        for name, body in self.jobs().items():
            if name not in ('scope', 'report'):
                self.assertRegex(body, r'needs: (scope\n|\[scope, discover, stored\])', name)

    def test_the_token_the_environment_and_the_write_permission_each_live_in_one_job(self):
        jobs = self.jobs()
        self.assertEqual([n for n, body in jobs.items() if 'secrets.' in body], ['discover'])
        self.assertEqual([n for n, body in jobs.items() if 'environment: agent' in body], ['discover'])
        self.assertEqual([n for n, body in jobs.items() if ': write' in body], ['report'])
        self.assertEqual(WORKFLOW.count('secrets.'), 1)
        self.assertNotIn('ANTHROPIC_API_KEY', WORKFLOW)

    def test_every_test_command_is_quiet_and_no_service_keeps_a_log(self):
        commands = re.findall(r'^.*(?:deploy/ci/|npm -w |-m unittest).*$', WORKFLOW, flags=re.M)
        self.assertEqual(len(commands), 12)
        for line in commands:
            # A folded `run: >-` block puts the wrapper on the command's own line.
            self.assertIn('daily_qa_report.py quiet ', line)
        self.assertEqual(WORKFLOW.count('image: '), WORKFLOW.count('--log-driver none'))

    def test_a_quiet_command_publishes_only_its_exit_status(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        child = ('import os, sys; print("hunter2 " + sys.argv[-1]); print("hunter2", file=sys.stderr); '
                 'open(os.environ["GITHUB_STEP_SUMMARY"], "a").write("hunter2"); sys.exit(3)')
        done = subprocess.run(
            [sys.executable, '-B', str(ROOT / 'tools/daily_qa_report.py'), 'quiet', sys.executable, '-c', child, '--', 'x'],
            env={**os.environ, 'GITHUB_STEP_SUMMARY': str(folder / 'summary')}, capture_output=True, text=True, check=False)
        self.assertEqual((done.returncode, done.stderr), (3, ''))
        self.assertEqual(done.stdout, f'{sys.executable} exited with status 3; its output is not published\n')
        self.assertFalse((folder / 'summary').exists())

    def test_the_report_expects_every_source_a_job_produces(self):
        expected = set(re.search(r'--expect "\$odoo,([^"]+)"', WORKFLOW).group(1).split(','))
        collected = set()
        for source in re.findall(r'daily_qa_report\.py collect (\S+)', WORKFLOW):
            if 'odoo' in source:
                continue
            shards = {'web': 3, 'rtl': 2}
            name = source.split('-${{')[0]
            collected |= {f'{name}-{n}' for n in range(1, shards[name] + 1)} if '${{' in source else {source}
        self.assertEqual(collected, expected)


if __name__ == '__main__':
    unittest.main()
