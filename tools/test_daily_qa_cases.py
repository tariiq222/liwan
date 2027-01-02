# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The stored daily QA cases: identity, promotion over separate runs, what is stored and trusted, and the workflow's own
commands. `gh` is an in-memory double; nothing reaches GitHub."""
import collections
import datetime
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
import daily_qa_cases
import daily_qa_report

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / '.github/workflows/daily-qa.yml').read_text(encoding='utf-8')
AREAS, ROWS = daily_qa_cases.context(ROOT)
NOW = datetime.datetime(2027, 1, 10, tzinfo=datetime.timezone.utc)


def storable_rows(area_id):
    return [key for key, row in ROWS.items()
            if row['area'] == area_id and row['status'] not in daily_qa.AUTOMATED_STATUSES
            and not daily_qa_report.looks_sensitive(row['title'], row['expected'])]


CRM_ROW, OTHER_CRM_ROW = storable_rows('crm')[:2]
GOTO = {'do': 'goto', 'path': '/crm'}
OPEN = {'do': 'click', 'role': 'button', 'name': 'فرصة جديدة'}
SEE = {'do': 'see', 'name': 'إلغاء'}
STEPS = [GOTO, OPEN, SEE]


def case(**changes):
    return {'area': 'crm', 'requirement': CRM_ROW, 'account': 'crm_manager', 'steps': STEPS, **changes}


def mark_of(steps=STEPS, account='crm_manager'):
    return daily_qa.identity(account, steps, AREAS['crm']['pages'])


def discovery(*cases, proposals=(), offered=(CRM_ROW, OTHER_CRM_ROW)):
    kept = daily_qa.validate({'cases': list(cases), 'proposals': list(proposals)}, list(offered), daily_qa.load_history(None))
    return {'evidence': {'success': True, 'reason': 'ok'}, 'offered': list(offered), **kept}


# What the workflow holds when Claude did not answer, or the history cache was lost.
NO_MODEL = {'evidence': {'success': False, 'reason': 'usage_limit'}, 'cases': [], 'proposals': []}


class FakeStore:
    """`gh` over one in-memory repository: issues, and comments as the REST API returns them."""

    def __init__(self, state=None, fail=()):
        self.state = state or {'issues': [], 'comments': [], 'next': 100}
        self.fail, self.calls = fail, []

    def __call__(self, *args):
        self.calls.append(args)
        verb = args[2] if args[:2] == ('api', '-X') else ' '.join(args[:2])
        verb = 'comments' if args[:2] == ('api', '--paginate') else verb
        if verb in self.fail:
            raise subprocess.CalledProcessError(1, 'gh')
        if verb == 'issue list':
            return json.dumps(self.state['issues'])
        if verb == 'issue create':
            number = len(self.state['issues']) + 1
            self.state['issues'].append({'number': number, 'url': f'https://github.test/issues/{number}',
                                         'body': args[args.index('--body') + 1], 'author': {'login': 'app/github-actions'}})
            return self.state['issues'][-1]['url'] + '\n'
        if verb == 'comments':
            return json.dumps([self.state['comments']])
        if verb == 'POST':
            self.comment(next(part for part in args if part.startswith('body='))[5:])
            return '{}'
        if verb == 'DELETE':
            gone = int(args[-1].rsplit('/', 1)[1])
            self.state['comments'] = [node for node in self.state['comments'] if node['id'] != gone]
            return ''
        raise AssertionError(args)

    def comment(self, body, login='github-actions[bot]', kind='Bot', edited=None, since='2027-01-09T02:00:00Z'):
        self.state['next'] += 1
        # Real ids are past 32 bits.
        self.state['comments'].append({'id': 5_000_000_000 + self.state['next'], 'body': body, 'created_at': since,
                                       'updated_at': edited or since, 'user': {'type': kind, 'login': login}})

    def entries(self):
        return [daily_qa_cases.parse_entry(node['body']) for node in self.state['comments']]

    def states(self):
        return [(entry['state'], entry['runs']) for entry in self.entries()]


def entry(state='permanent', runs=('1', '2'), steps=STEPS, requirement=CRM_ROW, **changes):
    return {'account': 'crm_manager', 'area': 'crm', 'expects': daily_qa_cases.expects_of(ROWS[requirement]),
            'identity': mark_of(steps), 'requirement': requirement, 'runs': list(runs), 'state': state, 'steps': steps,
            **changes}


def holding(*entries):
    store = FakeStore()
    store('issue', 'create', '--title', 't', '--body', daily_qa_cases.STORE_BODY)
    for item in entries:
        store.comment(daily_qa_cases.comment_of(item))
    return store


class Workspace(unittest.TestCase):
    def folder(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        return folder

    def explore(self, plan, outcomes=(), outcome='success'):
        """What the journeys job collects: every planned case passes unless OUTCOMES, by identity, says otherwise."""
        folder = self.folder()
        outcomes = dict(outcomes)
        lines = []
        for item in plan['cases']:
            path = next(step['path'] for step in item['steps'] if 'path' in step)
            row = {key: item[key] for key in ('id', 'area', 'source', 'requirement', 'account', 'fingerprint')}
            row |= {'also': item.get('also', []), 'status': 'pass', 'reason': 'ok', 'path': path}
            row |= outcomes.get(item['fingerprint'], {})
            lines.append(json.dumps(row))
        (folder / 'results.jsonl').write_text('\n'.join(lines), encoding='utf-8')
        return daily_qa_report.collect('explore', 'explore', outcome, folder / 'results.jsonl')

    def run_once(self, store, run_id, found=NO_MODEL, outcomes=(), attempt=1, outcome='success'):
        """One workflow run: load, plan, browser, save."""
        plan = daily_qa_cases.compose(daily_qa_cases.read_store(store), found)
        explore = self.explore(plan, outcomes, outcome)
        saved = daily_qa_cases.save(plan, explore, run_id, attempt, NOW, store)
        return plan, explore, saved

    def planned(self, plan, source):
        return [item['fingerprint'] for item in plan['cases'] if item['source'] == source]


class IdentityTest(unittest.TestCase):
    def test_titles_key_order_requirements_and_trivial_repeats_do_not_change_a_behaviour(self):
        same = [
            [dict(reversed(list(step.items()))) for step in STEPS],
            [GOTO, {'do': 'rendered'}, GOTO, OPEN, SEE, SEE],
        ]
        for steps in same:
            self.assertEqual(mark_of(steps), mark_of(), steps)
        both = [{'do': 'see', 'name': 'حفظ'}, SEE]
        self.assertEqual(mark_of([GOTO, OPEN, *both]), mark_of([GOTO, OPEN, *reversed(both)]))
        found = discovery(case(), case(requirement=OTHER_CRM_ROW))
        self.assertEqual((len(found['cases']), found['rejected']), (1, {'duplicate_case': 1}))

    def test_another_persona_assertion_or_action_order_is_another_behaviour(self):
        others = [[GOTO, OPEN, {'do': 'see', 'name': 'حفظ'}], [GOTO, OPEN, OPEN, SEE],
                  [GOTO, OPEN, SEE, {'do': 'see', 'name': 'حفظ'}]]
        self.assertEqual(len({mark_of(), *map(mark_of, others)}), 4)
        self.assertNotEqual(mark_of(account='reader'), mark_of())
        # The same steps where the account is expected to be refused are another expectation.
        refused = {'/crm': {'crm_manager': 'deny'}}
        self.assertNotEqual(daily_qa.identity('crm_manager', STEPS, refused), mark_of())


class ProposalTest(unittest.TestCase):
    def proposal(self, **changes):
        return {'area': 'crm', 'requirement': CRM_ROW, 'dimension': 'boundary', 'title_ar': 'اسم فرصة طويل جدًا',
                'why_ar': 'لم يذكر السجل حد الاسم', 'account': 'crm_manager', 'steps': STEPS, **changes}

    def test_a_meaningful_proposal_runs_and_unsupported_prose_stays_a_suggestion(self):
        found = discovery(proposals=[self.proposal()])
        self.assertEqual(([item['fingerprint'] for item in found['cases']], found['proposals'][0]['executable']),
                         ([mark_of()], True))
        weak = [
            [GOTO, {'do': 'see', 'name': 'إلغاء'}],                                  # a visit
            [GOTO, OPEN, {'do': 'not_see', 'name': 'إلغاء'}],                        # a lone absence
            [GOTO, OPEN, {'do': 'see', 'name': 'فرصة جديدة'}],                       # the label just pressed
            [GOTO, OPEN, {'do': 'path_is', 'path': '/crm'}],                         # the page just opened
            [GOTO, {'do': 'reload'}, SEE],                                          # no action
            [GOTO, SEE, OPEN],                                                      # ends on an action
            [GOTO, OPEN, {'do': 'goto', 'path': '/crm'}, SEE],                      # opens a page by address after acting
            [GOTO, {'do': 'evaluate', 'name': 'x'}],                                # outside the closed list
        ]
        for steps in weak:
            found = discovery(proposals=[self.proposal(steps=steps)])
            self.assertEqual((found['cases'], found['proposals'][0]['executable'], found['rejected']),
                             ([], False, {'unsupported_steps': 1}), steps)
        appears = [GOTO, {'do': 'not_see', 'name': 'إلغاء'}, OPEN, SEE]
        self.assertTrue(daily_qa.meaningful(appears))
        elsewhere = [GOTO, OPEN, {'do': 'goto', 'path': '/crm/settings'}, SEE]
        self.assertFalse(daily_qa.meaningful(elsewhere))
        for operation in ('back', 'new_tab', 'switch_tab', 'phone'):
            with self.subTest(operation=operation):
                self.assertFalse(daily_qa.meaningful([GOTO, OPEN, {'do': operation}, SEE]))
        self.assertTrue(daily_qa.meaningful([GOTO, {'do': 'phone'}, OPEN, SEE]))
        prose = self.proposal()
        del prose['steps'], prose['account']
        found = discovery(proposals=[prose])
        self.assertEqual((found['cases'], len(found['proposals']), found['rejected']), ([], 1, {}))

    def test_a_requirement_must_be_a_current_row_of_the_same_area(self):
        foreign = storable_rows('chat')[0]
        for requirement in (foreign, 'crm.md#CRM-99999', None, ['x']):
            found = discovery(case(requirement=requirement), offered=(CRM_ROW, foreign, 'crm.md#CRM-99999'))
            self.assertEqual(found['cases'], [], requirement)


class LifecycleTest(Workspace):
    def test_two_separate_runs_promote_and_the_case_then_runs_without_claude(self):
        store = FakeStore()
        plan, _explore, saved = self.run_once(store, '11', discovery(case()))
        self.assertEqual((self.planned(plan, 'ai'), saved['added'], saved['failed']), ([mark_of()], 1, False))
        self.assertEqual(store.states(), [('pending', ['11'])])
        # A rerun of the run, or the step running twice, never counts as a second run.
        for run_id, attempt in (('11', 2), ('11', 1), ('12', 2)):
            self.run_once(store, run_id, attempt=attempt)
            self.assertEqual(store.states(), [('pending', ['11'])], (run_id, attempt))
        # The next run has no model and no cache: the pending case replays from the tracking issue.
        plan, _explore, saved = self.run_once(store, '12')
        self.assertEqual((self.planned(plan, 'pending'), saved['promoted']), ([mark_of()], 1))
        self.assertEqual(store.states(), [('permanent', ['11', '12'])])
        for run_id in ('13', '14'):
            plan, _explore, saved = self.run_once(store, run_id)
            self.assertEqual((self.planned(plan, 'regression'), saved['permanent']), ([mark_of()], 1))
        self.assertEqual(len(store.state['issues']), 1)
        self.assertEqual(store.states(), [('permanent', ['11', '12'])])

    def test_the_model_proposing_a_stored_behaviour_again_is_a_duplicate(self):
        store = holding(entry())
        variant = [dict(reversed(list(step.items()))) for step in [GOTO, GOTO, OPEN, SEE, SEE]]
        plan, _explore, saved = self.run_once(store, '3', discovery(case(steps=variant, requirement=OTHER_CRM_ROW)))
        self.assertEqual((self.planned(plan, 'ai'), plan['counts']['duplicate'], saved['added']), ([], 1, 0))
        self.assertEqual([item['fingerprint'] for item in plan['cases']].count(mark_of()), 1)

    def test_only_a_clean_outcome_advances_a_pending_case(self):
        for status, reason, vacuous, left in (('flaky', 'step_see', False, []), ('review', 'step_see', False, []),
                                              ('pass', 'ok', True, []), ('fail', 'http_500', False, []),
                                              ('blocked', 'no_write_dropped', False, [('pending', ['1'])])):
            store = holding(entry('pending', ['1']))
            outcome = {'status': status, 'reason': reason, **({'vacuous': True} if vacuous else {})}
            self.run_once(store, '2', outcomes={mark_of(): outcome})
            self.assertEqual(store.states(), left, (status, vacuous))
        store = holding(entry('pending', ['1']))
        _plan, _explore, saved = self.run_once(store, '2', outcome='skipped')
        self.assertEqual((saved['skipped'], store.states()), ('incomplete', [('pending', ['1'])]))

    def test_a_new_case_that_did_not_run_clean_is_not_stored_and_a_stale_pending_one_expires(self):
        store = FakeStore()
        _plan, _explore, saved = self.run_once(store, '1', discovery(case()),
                                               {mark_of(): {'status': 'review', 'reason': 'step_see'}})
        self.assertEqual((saved['added'], dict(saved['not_stored']), store.state['issues']), (0, {'unclean': 1}, []))
        store = holding()
        store.comment(daily_qa_cases.comment_of(entry('pending', [])), since='2026-12-01T00:00:00Z')
        _plan, _explore, saved = self.run_once(store, '2', outcomes={mark_of(): {'status': 'blocked', 'reason': 'step_click'}})
        self.assertEqual((saved['dropped'], store.states()), (1, []))

    def test_a_new_case_without_a_clean_run_is_never_stored(self):
        blocked = {'status': 'blocked', 'reason': 'step_click'}
        # Blocked itself, and clean in an area another withheld failure froze.
        frozen = next(item['fingerprint'] for item in daily_qa.smoke_cases() if item['area'] == 'crm')
        for outcomes in ({mark_of(): blocked}, {frozen: {'status': 'fail', 'reason': 'unexpected_access'}}):
            store = FakeStore()
            _plan, _explore, saved = self.run_once(store, '1', discovery(case()), outcomes)
            self.assertEqual((saved['added'], dict(saved['not_stored']), store.state['issues']), (0, {'unclean': 1}, []))

    def test_a_case_the_store_did_not_take_can_be_discovered_again(self):
        def next_history(found, explore):
            built = daily_qa_report.build_report([explore], ['explore'], found, daily_qa.load_history(None), 1)
            return built['history']

        found = discovery(case())
        for fail, limit in ((('POST',), 40), (('issue list',), 40), ((), 0)):
            store = holding()
            store.fail = fail
            with mock.patch.object(daily_qa_cases, 'PENDING_LIMIT', limit):
                _plan, explore, saved = self.run_once(store, '1', found)
            self.assertEqual((saved['added'], store.states()), (0, []), fail)
            again = daily_qa.validate({'cases': [case()]}, [CRM_ROW], next_history(found, explore))
            self.assertEqual([item['fingerprint'] for item in again['cases']], [mark_of()], fail)
            store.fail = ()
            self.run_once(store, '2', {**found, **again})
            self.assertEqual(store.states(), [('pending', ['2'])])
        # A case that can never be stored is remembered, so it is not proposed forever.
        weak = discovery(case(steps=[GOTO, SEE]))
        _plan, explore, _saved = self.run_once(FakeStore(), '1', weak)
        self.assertEqual(next_history(weak, explore)['cases'], [mark_of([GOTO, SEE])])

    def test_limits_keep_the_browser_run_bounded(self):
        with mock.patch.object(daily_qa_cases, 'PERMANENT_LIMIT', 0):
            store = holding(entry('pending', ['1']))
            _plan, _explore, saved = self.run_once(store, '2')
        self.assertEqual((dict(saved['not_stored']), store.states()), ({'permanent_limit': 1}, [('pending', ['1'])]))
        with mock.patch.object(daily_qa_cases, 'PENDING_LIMIT', 0):
            _plan, _explore, saved = self.run_once(FakeStore(), '1', discovery(case()))
        self.assertEqual(dict(saved['not_stored']), {'pending_limit': 1})

    def test_a_failed_write_keeps_the_old_entry_and_a_half_done_one_is_cleaned_up(self):
        store = holding(entry('pending', ['1']))
        store.fail = ('POST',)
        _plan, _explore, saved = self.run_once(store, '2')
        self.assertEqual((saved['failed'], saved['promoted'], store.states()), (True, 0, [('pending', ['1'])]))
        store.fail = ('DELETE',)
        _plan, _explore, saved = self.run_once(store, '3')
        self.assertEqual((saved['failed'], len(store.states())), (True, 2))
        store.fail = ()
        plan, _explore, saved = self.run_once(store, '4')
        self.assertEqual((self.planned(plan, 'regression'), self.planned(plan, 'pending')), ([mark_of()], []))
        self.assertEqual((saved['failed'], store.states()), (False, [('permanent', ['1', '3'])]))


class SharedBehaviourTest(Workspace):
    def test_one_entry_of_a_behaviour_counts_whatever_the_order_of_requirements(self):
        permanent = entry()
        older = entry('pending', ['2'], requirement=OTHER_CRM_ROW)
        newer = entry('pending', ['3'])
        stale = entry('pending', ['3'], expects='0' * 16)
        shared = entry('pending', ['3'], requirement=OTHER_CRM_ROW)
        for pair, left in (((permanent, shared), ('permanent', ['1', '2'])),
                           ((newer, older), ('permanent', ['3', '4']))):
            for stored in (pair, pair[::-1]):
                store = holding(*stored, stale)
                with mock.patch.object(daily_qa_cases, 'PENDING_LIMIT', 1):
                    plan, _explore, saved = self.run_once(store, '4')
                self.assertEqual([item['requirement'] for item in plan['cases'] if item['fingerprint'] == mark_of()],
                                 [CRM_ROW])
                self.assertEqual((saved['permanent'], saved['pending'], saved['failed']), (1, 0, False))
                self.assertCountEqual(store.states(), [left, ('pending', ['3'])])
                self.assertIn(daily_qa_cases.comment_of(stale), [node['body'] for node in store.state['comments']])

    def test_a_failed_cleanup_keeps_the_proven_entry_and_a_second_proven_one_stays(self):
        store = holding(entry(), entry('pending', ['3'], requirement=OTHER_CRM_ROW))
        store.fail = ('DELETE',)
        _plan, _explore, saved = self.run_once(store, '4')
        self.assertEqual((saved['failed'], store.states()), (True, [('permanent', ['1', '2']), ('pending', ['3'])]))
        store = holding(entry(), entry(requirement=OTHER_CRM_ROW))
        plan, _explore, saved = self.run_once(store, '4')
        self.assertEqual((self.planned(plan, 'regression'), saved['permanent'], len(store.states())), ([mark_of()], 1, 2))


class RegressionTest(Workspace):
    def test_a_permanent_case_failing_again_is_a_regression_issue_and_stays(self):
        store = holding(entry())
        failing = {mark_of(): {'status': 'fail', 'reason': 'step_see', 'path': '/crm'}}
        before = list(store.state['comments'])
        _plan, explore, _saved = self.run_once(store, '3', outcomes=failing)
        built = daily_qa_report.build_report([explore], ['explore'], NO_MODEL, daily_qa.load_history(None), 3,
                                             stored=daily_qa_cases.read_store(store))
        [finding] = built['publish']
        self.assertEqual(finding['evidence']['case'], mark_of())
        self.assertIn('## تراجعات في الحالات الدائمة', built['summary'])
        title, body = daily_qa_report.issue_of(finding, {'crm': 'CRM'}, 'https://github.test/run')
        self.assertIn('تراجع في حالة دائمة', title)
        self.assertIn(mark_of(), body)
        self.assertEqual(store.state['comments'], before, 'a failing case is never removed')
        # Two cases failing alike on one page are two findings, and neither merges with a checked-in one.
        other = [GOTO, OPEN, {'do': 'see', 'name': 'حفظ'}]
        store = holding(entry(), entry(steps=other))
        failing[mark_of(other)] = failing[mark_of()]
        _plan, explore, _saved = self.run_once(store, '4', outcomes=failing)
        self.assertEqual(len(daily_qa_report.findings_of([explore], list(AREAS.values()), {}, set())), 2)


class StaleTest(Workspace):
    def stale(self, item):
        store = holding(item)
        before = list(store.state['comments'])
        plan, _explore, saved = self.run_once(store, '3')
        self.assertEqual(self.planned(plan, 'regression'), [])
        self.assertEqual(store.state['comments'], before, 'quarantined, not removed')
        self.assertIn('معزولة', daily_qa_cases.summary_of(plan, saved))
        return plan['stale'][0]['reason']

    def test_drift_of_the_requirement_permission_or_eligibility_quarantines(self):
        self.assertEqual(self.stale(entry(expects='0' * 16)), 'requirement_changed')
        self.assertEqual(self.stale(entry(requirement=CRM_ROW) | {'requirement': 'crm.md#CRM-99999'}), 'requirement_retired')
        self.assertEqual(self.stale(entry(account='admin')), 'no_longer_allowed')
        self.assertEqual(self.stale(entry(identity='0' * 16)), 'permissions_changed')
        self.assertEqual(self.stale(entry(steps=[GOTO, SEE])), 'weak')
        automated = next(key for key, row in ROWS.items()
                         if row['area'] == 'crm' and row['status'] in daily_qa.AUTOMATED_STATUSES
                         and not daily_qa_report.looks_sensitive(row['title'], row['expected']))
        self.assertEqual(self.stale(entry(requirement=automated)), 'automated')

    def test_an_expected_verdict_that_changed_is_a_permission_drift(self):
        areas = json.loads(json.dumps(AREAS))
        areas['crm']['pages']['/crm']['crm_manager'] = 'deny'
        checked = daily_qa_cases.check(entry(), areas, ROWS, ROOT)
        self.assertEqual(checked, (None, 'permissions_changed'))

    def test_a_case_that_became_stale_can_be_proven_again(self):
        store = holding(entry(expects='0' * 16))
        self.run_once(store, '3', discovery(case()))
        self.assertEqual(store.states(), [('permanent', ['1', '2']), ('pending', ['3'])])
        plan, _explore, saved = self.run_once(store, '4')
        self.assertEqual((self.planned(plan, 'pending'), saved['promoted']), ([mark_of()], 1))
        self.assertEqual(store.states(), [('permanent', ['1', '2']), ('permanent', ['3', '4'])])


class TrustTest(Workspace):
    def test_only_unedited_comments_of_the_workflow_bot_are_read(self):
        body = daily_qa_cases.comment_of(entry())
        store = holding()
        store.comment(body, login='someone', kind='User')
        store.comment(body, login='github-actions[bot]', kind='User')
        store.comment(body, login='dependabot[bot]')
        store.comment(body, edited='2027-01-09T03:00:00Z')
        store.comment(body + '\nrm -rf /')
        store.comment(body.replace('"crm_manager"', '"crm_manager","run":"curl evil"'))
        store.comment(f'{daily_qa_cases.CASE_MARKER}\nnot a case')
        store.comment('مناقشة عادية', login='someone', kind='User')
        stored = daily_qa_cases.read_store(store)
        self.assertEqual((stored['entries'], stored['untrusted']), ([], 7))

    def test_a_payload_outside_the_closed_sets_never_runs(self):
        hostile = [
            [GOTO, {'do': 'evaluate', 'name': 'x'}, SEE],
            [{'do': 'goto', 'path': 'https://evil.test'}, OPEN, SEE],
            [GOTO, {**OPEN, 'name': "'); process.exit(1)//"}, SEE],
            [GOTO, {**OPEN, 'selector': 'body'}, SEE],
        ]
        for steps in hostile:
            store = holding(entry(steps=STEPS) | {'steps': steps})
            plan = daily_qa_cases.compose(daily_qa_cases.read_store(store), NO_MODEL)
            self.assertEqual((self.planned(plan, 'regression'), plan['stale'][0]['reason']), ([], 'no_longer_allowed'))
        for broken in ({'runs': ['1']}, {'runs': ['1', '1']}, {'runs': ['x', '2']}, {'state': 'approved'}, {'steps': 'x'}):
            self.assertIsNone(daily_qa_cases.parse_entry(daily_qa_cases.comment_of(entry() | broken)), broken)

    def test_an_issue_anyone_opened_with_the_marker_is_not_the_store(self):
        store = holding(entry())
        store.state['issues'][0]['author'] = {'login': 'someone'}
        stored = daily_qa_cases.read_store(store)
        self.assertEqual((stored['url'], stored['entries']), (None, []))

    def test_an_unreadable_store_changes_nothing_and_turns_the_run_red(self):
        for fail in ('issue list', 'comments'):
            store = holding(entry('pending', ['1']))
            store.fail, store.calls = (fail,), []
            plan, explore, saved = self.run_once(store, '2', discovery(case(steps=[GOTO, OPEN, {'do': 'see', 'name': 'حفظ'}])))
            self.assertEqual((saved['available'], saved['failed'], saved['reason']), (False, True, 'gh_failed'))
            self.assertFalse([call for call in store.calls if call[:2] == ('api', '-X') or call[:2] == ('issue', 'create')])
            self.assertIn('تعذّرت قراءة السجل', daily_qa_cases.summary_of(plan, saved))
            for stored in (daily_qa_cases.read_store(store), {}):
                built = daily_qa_report.build_report([explore], ['explore'], {'evidence': {'success': True}},
                                                     daily_qa.load_history(None), 2, stored=stored)
                self.assertTrue(built['failed'])
                self.assertIn('`stored`', built['summary'])

        def garbled(*_args):
            return 'not json'

        self.assertEqual(daily_qa_cases.read_store(garbled), {'available': False, 'reason': 'invalid_response'})


class PrivacyTest(Workspace):
    def test_a_sensitive_case_is_never_stored(self):
        denied = next(key for key, row in ROWS.items()
                      if row['area'] == 'crm' and daily_qa_report.looks_sensitive(row['title'], row['expected']))
        store = FakeStore()
        _plan, _explore, saved = self.run_once(store, '1', discovery(case(requirement=denied), offered=(denied,)))
        self.assertEqual((saved['added'], dict(saved['not_stored']), store.state['issues']), (0, {'sensitive': 1}, []))

    def test_what_is_stored_never_tells_which_case_was_withheld(self):
        other = [GOTO, OPEN, {'do': 'see', 'name': 'حفظ'}]
        found = discovery(case(steps=other))
        stored = [entry('pending', ['1']), entry()]
        stored[1] = entry(steps=[GOTO, OPEN, {'do': 'see', 'name': 'تأكيد'}])
        plan = daily_qa_cases.compose(daily_qa_cases.read_store(holding(*stored)), found)
        withheld = [item['fingerprint'] for item in plan['cases'] if item['area'] == 'crm' and not item.get('also')]
        states = set()
        for mark in withheld:
            store = holding(*stored)
            _plan, explore, saved = self.run_once(store, '2', found,
                                                  {mark: {'status': 'fail', 'reason': 'unexpected_access'}})
            self.assertEqual((explore['tests'], explore['clean'], explore['unclean']), ([], [], []))
            states.add((json.dumps(store.state), json.dumps(collections.Counter(saved['not_stored'])), saved['added']))
        self.assertGreater(len(withheld), 3)
        # The same comments whichever crm case failed: no case advances, none is dropped, the new one is not stored.
        self.assertEqual(len(states), 1)


class CommandLineTest(Workspace):
    """The workflow's own commands, run by a shell against a `gh` executable that keeps the repository in a file."""

    def command(self, name):
        block = WORKFLOW.split(f'- name: {name}\n', 1)[1].split('\n      - ', 1)[0]
        style, _, body = block.split('run:', 1)[1].partition('\n')
        if not body.strip():
            return style.strip()
        lines = textwrap.dedent(body).strip()
        return ' '.join(lines.split('\n')) if style.strip() == '>-' else lines

    def fake_gh(self, folder):
        script = folder / 'gh'
        script.write_text(textwrap.dedent(f"""\
            #!{sys.executable}
            import json, pathlib, sys
            sys.path.insert(0, {str(ROOT / 'tools')!r})
            from test_daily_qa_cases import FakeStore
            path = pathlib.Path({str(folder / 'repository.json')!r})
            store = FakeStore(json.loads(path.read_text()) if path.is_file() else None)
            sys.stdout.write(store(*sys.argv[1:]))
            path.write_text(json.dumps(store.state))
            """), encoding='utf-8')
        script.chmod(script.stat().st_mode | stat.S_IEXEC)

    def test_load_plan_and_save_run_as_the_workflow_writes_them(self):
        folder = self.folder()
        self.fake_gh(folder)
        (folder / 'python3').symlink_to(sys.executable)
        for run_id, found in (('501', discovery(case())), ('502', NO_MODEL)):
            temp = folder / run_id
            env = {**os.environ, 'PATH': f'{folder}{os.pathsep}{os.environ["PATH"]}', 'RUNNER_TEMP': str(temp),
                   'GITHUB_RUN_ID': run_id, 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_STEP_SUMMARY': str(temp / 'step.md'),
                   'PYTHONDONTWRITEBYTECODE': '1'}
            daily_qa.write_json(temp / 'discovery/discovery.json', found)

            def shell(step):
                done = subprocess.run(['bash', '-euo', 'pipefail', '-c', self.command(step)], cwd=ROOT, env=env,
                                      capture_output=True, text=True, check=False)
                self.assertEqual(done.returncode, 0, (step, done.stderr[-2000:]))

            shell('Load the stored cases')
            shell('Build the exploration plan')
            plan = json.loads((temp / 'plan.json').read_text(encoding='utf-8'))
            daily_qa.write_json(temp / 'results/explore.json', self.explore(plan))
            daily_qa.write_json(temp / 'report/findings.json', [])
            (temp / 'report/summary.md').write_text('report\n', encoding='utf-8')
            shell('Keep the cases that proved themselves')
            summary = (temp / 'report/summary.md').read_text(encoding='utf-8')
            self.assertIn('## الحالات الدائمة', summary)
            self.assertIn('https://github.test/issues/1', summary)
        state = json.loads((folder / 'repository.json').read_text(encoding='utf-8'))
        self.assertEqual(FakeStore(state).states(), [('permanent', ['501', '502'])])

    def test_the_store_has_its_own_read_only_job_and_only_the_report_writes(self):
        jobs = WORKFLOW.split('\njobs:\n', 1)[1]
        stored = jobs.split('\n  stored:\n', 1)[1].split('\n  odoo:\n', 1)[0]
        self.assertIn('issues: read', stored)
        self.assertNotIn('secrets.', stored)
        self.assertEqual(re.findall(r'(\w[\w-]*): write', WORKFLOW), ['issues'])
        report = jobs.split('\n  report:\n', 1)[1]
        self.assertIn('--stored "$RUNNER_TEMP/stored/stored.json"', report)
        self.assertIn('needs: [scope, discover, stored,', report)
        self.assertLess(report.index('Keep the cases that proved themselves'), report.index('name: daily-qa-report'))


if __name__ == '__main__':
    unittest.main()
