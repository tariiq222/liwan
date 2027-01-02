# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Daily QA evidence: collect what each job executed, write the Arabic report and file one issue per confirmed failure.

    python3 -B tools/daily_qa_report.py quiet COMMAND [ARG...]
    python3 -B tools/daily_qa_report.py collect SOURCE KIND --outcome success [--input DIR|FILE] --out DIR
    python3 -B tools/daily_qa_report.py report --results DIR --expect a,b --discovery FILE --history FILE --out DIR \
        [--stored FILE]
    python3 -B tools/daily_qa_report.py issues --findings FILE --run-url URL [--history FILE]

The repository is public. `quiet` keeps a stage's output out of the job log. `collect` screens every result on its full
original strings: whatever looks like access or isolation is only counted by area and status, with no record of its own,
and a test that may be named keeps code identifiers only. An issue needs one specific failed test that may be named. A
source with no executed evidence, a blocked case, a failure that names no test or a failed discovery makes the run
incomplete and red, never a product issue. Failures over the per-run limit stay queued.

Of the exploratory cases that may be stored (tools/daily_qa_cases.py), `collect` also says which ran clean and which did
not, by behaviour identity. In an area with any withheld non-pass it says neither about any of them, so what is stored
later never tells which case was withheld.
"""
# ruff: noqa: T201 -- command-line evidence
from __future__ import annotations

import argparse
import collections
import functools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

try:
    from daily_qa import (
        AUTOMATED_STATUSES,
        ROOT,
        fingerprint,
        load_history,
        load_manifest,
        meaningful,
        module_areas,
        register_rows,
        write_json,
    )
except ModuleNotFoundError:  # imported as tools.daily_qa_report
    from tools.daily_qa import (
        AUTOMATED_STATUSES,
        ROOT,
        fingerprint,
        load_history,
        load_manifest,
        meaningful,
        module_areas,
        register_rows,
        write_json,
    )

# Existing repository labels only; this tool never creates one.
LABELS = ('bug', 'priority:P2', 'area:quality', 'state:triage')
# Only the workflow's own issues may mark a failure as filed: anyone can paste a marker into a public issue.
ISSUE_AUTHORS = ('app/github-actions', 'github-actions')
FINDING_KINDS = ('odoo', 'playwright', 'vitest', 'explore')
# A stage has only its step outcome, so it can make a run incomplete and never names a failure.
RESULT_KINDS = (*FINDING_KINDS, 'stage')
TEST_PATH = r'(?:apps|packages|odoo-addons|vendor/web-layer|vendor/odoo-addons)/[A-Za-z0-9_./\[\]-]+\.(?:py|ts|mjs|js)'
EVIDENCE = {
    'file': re.compile(TEST_PATH),
    'test': re.compile(r'[A-Za-z_]\w*\.[A-Za-z_]\w*'),
    'source': re.compile(r'[a-z][a-z0-9-]*'),
    'reason': re.compile(r'[a-z][a-z0-9_]*'),
    'path': re.compile(r'/[a-z0-9/-]*'),
    'account': re.compile(r'[a-z_]+'),
    'scenario': re.compile(r'[A-Z]{2,}-\d+[a-z]?'),
    'case': re.compile(r'[0-9a-f]{16}'),
}
MARKER = re.compile(r'<!-- qa-daily:([0-9a-f]{16}) -->')
MAX_NEW_ISSUES = 10
HISTORY_LIMIT = 3000
OTHER = 'other'
# A result matching this may be a security finding: it is counted and never described. Deliberately broad, so a benign
# failure may be withheld too. Arabic is matched without diacritics, with alef, alef maqsura and ta marbuta unified.
SENSITIVE = re.compile(
    r'(?i)secur|vuln|attack|malicious|abuse|protect|perm|access|capabilit|role|acl|record.?rule|ir\.rule|rules?_|auth|'
    r'token|secret|password|passwd|credential|api.?key|login|sign.?in|signature|signed|signing|otp|mfa|totp|csrf|cors|'
    r'ssrf|xss|inject|travers|sanitiz|escap|redirect|spoof|forg|tamper|replay|hmac|encrypt|decrypt|cipher|isolat|tenant|'
    r'branch|company|sudo|forbid|deny|denied|denies|denial|refus|reject|disallow|not.?allowed|cannot|never|restrict|'
    r'revok|revoc|foreign|another|other.?user|cross|member|outsider|stranger|guest|anonym|portal|public|owner|admin|'
    r'identity|verif|hook|idor|visib|hidden|hide|privat|leak|expos|disclos|redact|sensitive|download|attachment|invit|'
    r'session|scope|escalat|bypass|unauth|403|401|'
    r'صلاح|عزل|دخول|دعوه|رمز|فرع|امان|امني|الامن|خصوص|سريه|اسرار|رفض|مرفوض|منع|حظر|محظور|اجنبي|عضو|اعضاء|سحب|وصول|'
    r'مصادق|تخويل|مخول|اختراق|ثغر|تسريب|تسرب|تشفير|مشفر|مرور|توقيع|جلسه|شركه اخري|مستخدم اخر|مالك|مخفي|اخفاء|حساس')
ARABIC_MARKS = re.compile(r'[\u0640\u064b-\u065f\u0670]')
ARABIC_FORMS = str.maketrans('أإآٱىة', 'اااايه')
SENSITIVE_AREAS = ('access', 'onboarding')
# A limited account's failure is withheld, unless it is the account its area is used with first (reader on tasks).
LOW_PRIVILEGE = ('anonymous', 'no_roles', 'reader')
# A queued finding screened by an older rule is dropped: its title is gone, so it cannot be checked again.
SCREEN = fingerprint('screen', SENSITIVE.pattern, SENSITIVE_AREAS, LOW_PRIVILEGE)
SCREENED_EVIDENCE = ('file', 'test', 'path', 'reason')
SCENARIO_ID = re.compile(r'\b[A-Z]{2,}-\d+[a-z]?\b')
CITED_PATH = re.compile(r'[\w./\[\]-]+\.(?:py|ts|mjs|js)\b')
CITED_METHOD = re.compile(r'\btest_\w+')
EXECUTED = ('pass', 'fail', 'flaky', 'review')
LISTED_CASE = ('id', 'requirement', 'account', 'reason', 'path')
# The sources of a case that may become permanent; a permanent one is a `regression`.
CANDIDATE_SOURCES = ('ai', 'pending')

ODOO_LOG = r'odoo\.addons\.(liwan_\w+)\.tests\.(\w+): '
ODOO_STARTED = re.compile(ODOO_LOG + r'Starting (\w+)\.(test\w*) \.\.\.')
ODOO_SKIPPED = re.compile(ODOO_LOG + r'skipped (\w+)\.(test\w*)')
ODOO_FAILED = re.compile(r' ERROR \S+ ' + ODOO_LOG + r'(?:FAIL|ERROR): (.*)$')
PLAYWRIGHT_STATUS = {'expected': 'pass', 'unexpected': 'fail', 'flaky': 'flaky', 'skipped': 'skip'}
VITEST_STATUS = {'passed': 'pass', 'failed': 'fail'}


def odoo_tests(logs: list[str]) -> list[dict]:
    """Per-test outcomes of `--log-level=test` logs of the LiwanOS addons."""
    status: dict[tuple, str] = {}
    for text in logs:
        for line in text.splitlines():
            if found := ODOO_STARTED.search(line):
                status.setdefault(found.groups(), 'pass')
            elif found := ODOO_SKIPPED.search(line):
                status[found.groups()] = 'skip'
            elif found := ODOO_FAILED.search(line):
                module, file, rest = found.groups()
                if name := re.search(r'(\w+)\.(test\w*)', rest.split('(')[0]):
                    status[(module, file, *name.groups())] = 'fail'
                else:
                    status[module, file, 'setUpClass', 'setUpClass'] = 'error'
    return [{'module': module, 'file': f'{file}.py', 'name': f'{case}.{method}', 'status': value}
            for (module, file, case, method), value in sorted(status.items())]


def playwright_tests(report: dict, prefix: str) -> list[dict]:
    tests = []

    def walk(suite, titles):
        titles = [*titles, suite.get('title', '')]
        for spec in suite.get('specs', []):
            for test in spec.get('tests', []):
                tests.append({'file': prefix + spec.get('file', ''), 'name': spec.get('title', ''),
                              'context': ' '.join(titles), 'status': PLAYWRIGHT_STATUS.get(test.get('status'), 'skip')})
        for child in suite.get('suites', []):
            walk(child, titles)

    for suite in report.get('suites', []):
        walk(suite, [])
    return tests


def vitest_tests(report: dict, root: Path = ROOT) -> list[dict]:
    tests = []
    for suite in report.get('testResults', []):
        name = suite.get('name', '')
        file = re.sub(r'^.*?(?=(?:apps|packages|vendor/web-layer)/)', '', name) if name else ''
        if name.startswith(str(root)):
            file = Path(name).relative_to(root).as_posix()
        results = suite.get('assertionResults', [])
        tests += [{'file': file, 'name': item.get('fullName') or item.get('title', ''),
                   'status': VITEST_STATUS.get(item.get('status'), 'skip')} for item in results]
        if not results and suite.get('status') == 'failed':
            tests.append({'file': file, 'name': 'suite failed to load', 'status': 'error'})
    return tests


def collect(source: str, kind: str, outcome: str, path: Path | None) -> dict:
    tests: list[dict] = []
    if path is not None and path.exists():
        if kind == 'odoo':
            tests = odoo_tests([log.read_text(encoding='utf-8', errors='replace') for log in sorted(path.glob('*.log'))])
        elif kind == 'playwright':
            for report in sorted(path.glob('*.json')):
                tests += playwright_tests(json.loads(report.read_text(encoding='utf-8')), 'apps/web/e2e/')
        elif kind == 'vitest':
            for report in sorted(path.glob('*.json')):
                tests += vitest_tests(json.loads(report.read_text(encoding='utf-8')))
        elif kind == 'explore':
            tests = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    result = {'source': source, 'kind': kind, 'outcome': outcome, 'tests': tests}
    return screened(result, load_manifest()['areas'], module_areas())


def area_of(result: dict, test: dict, areas: list[dict], modules: dict[str, str]) -> str:
    if result['kind'] == 'odoo':
        if test.get('module') == 'liwan_platform_center':
            return 'onboarding'
        return modules.get(test.get('module'), OTHER)
    for area in areas:
        if result['source'] in area['sources']:
            return area['id']
    # The real-Odoo acceptance files mix areas, so their titles decide before their file name.
    if '/real-odoo' in test['file']:
        for area in areas:
            if area['titles'] and re.search(area['titles'], test['name']):
                return area['id']
    return next((area['id'] for area in areas if re.search(area['tests'], test['file'])), OTHER)


def looks_sensitive(*texts: str) -> bool:
    return any(SENSITIVE.search(ARABIC_MARKS.sub('', text).translate(ARABIC_FORMS)) for text in texts)


def cite(key: str) -> str:
    """The opaque form under which a result and a register row name the same test, file or scenario."""
    return fingerprint('cite', key)


@functools.cache
def requirement_titles(root: Path) -> dict[str, str]:
    return {row['key']: row['title'] for row in register_rows(root)[0]}


def private_case(case: dict, areas: list[dict], root: Path) -> bool:
    """Whether a case is sensitive whatever happens to it: by its area, its account or its requirement."""
    area = next((item for item in areas if item['id'] == case['area']), None)
    limited = case['account'] in LOW_PRIVILEGE and (area is None or case['account'] != area['accounts'][0])
    title = requirement_titles(root).get(case.get('requirement'), '')
    return limited or case['area'] in SENSITIVE_AREAS or looks_sensitive(title)


def ineligibility(case: dict, areas: list[dict], rows: dict, root: Path) -> str | None:
    """Why a valid case may not be stored, or stay stored."""
    row = rows[case['requirement']]
    words = [step[key] for step in case['steps'] for key in ('name', 'path') if key in step]
    if private_case(case, areas, root) or looks_sensitive(row['title'], row['expected'], *words):
        return 'sensitive'
    if row['status'] in AUTOMATED_STATUSES:
        return 'automated'
    return None if meaningful(case['steps']) else 'weak'


def covered_areas(case: dict) -> list[str]:
    """The case's area and every further area the same behaviour stands for."""
    return [case['area'], *case.get('also', [])]


def screen_case(case: dict, areas: list[dict], root: Path) -> dict:
    """A case private in any area it covers is private in all of them."""
    record = {'status': case['status'], 'area': case['area'], 'sensitive': True}
    private = any(private_case({**case, 'area': area}, areas, root) for area in covered_areas(case))
    if private or looks_sensitive(case['reason'], case['path']):
        return record
    record |= {'sensitive': False, **{key: case.get(key) for key in LISTED_CASE}}
    # A permanent case is its own finding: it must not merge with another failure of the same page.
    if case.get('source') == 'regression':
        return record | {'case': case['fingerprint'], 'ident': fingerprint('regression', case['fingerprint'])}
    return record | {'ident': fingerprint('explore', f'{case["reason"]} {case["path"]}')}


def screen_test(result: dict, test: dict, areas: list[dict], modules: dict[str, str], root: Path) -> dict:
    """What of one test result may leave its job: the title is read here, whole, and never written."""
    module, name, file = test.get('module', ''), test['name'], test['file']
    if result['kind'] == 'odoo':
        base = 'vendor/odoo-addons' if (root / 'vendor/odoo-addons' / module).is_dir() else 'odoo-addons'
        file = f'{base}/{module}/tests/{file}'
    area = area_of(result, test, areas, modules)
    scenarios = sorted(set(SCENARIO_ID.findall(name)))
    cited_titles = [title for key, title in requirement_titles(root).items() if key.split('#')[1] in scenarios]
    record = {'status': test['status'], 'area': area, 'sensitive': True}
    if area in SENSITIVE_AREAS or looks_sensitive(module, file, name, test.get('context', ''), *cited_titles):
        return record
    method = [name.split('.')[-1]] if result['kind'] == 'odoo' else []
    record |= {'sensitive': False, 'file': file, 'scenarios': scenarios,
               'ident': fingerprint(result['kind'], f'{module} {test["file"]}::{name}'),
               'cites': sorted(map(cite, {file, *scenarios, *method}))}
    if result['kind'] == 'odoo':
        record |= {'module': module, 'name': name}
    return record


def candidate_outcomes(cases: list[tuple[dict, bool]]) -> dict[str, list[str]]:
    """Which storable cases ran clean and which did not, from (case, withheld) pairs. A blocked case is neither. A clean
    run that observed its expectation before acting proves nothing and counts against it."""
    frozen = {area for case, withheld in cases if withheld and case['status'] != 'pass' for area in covered_areas(case)}
    outcomes: dict[str, set[str]] = {'clean': set(), 'unclean': set()}
    for case, withheld in cases:
        if withheld or case.get('source') not in CANDIDATE_SOURCES or frozen & set(covered_areas(case)):
            continue
        if case['status'] == 'pass' and not case.get('vacuous'):
            outcomes['clean'].add(case['fingerprint'])
        elif case['status'] != 'blocked':
            outcomes['unclean'].add(case['fingerprint'])
    return {key: sorted(value) for key, value in outcomes.items()}


def screened(result: dict, areas: list[dict], modules: dict[str, str], root: Path = ROOT) -> dict:
    """The publishable form of a result; a collected result is already in it. A test that may be named keeps a record.
    Anything sensitive, and every passed exploratory case, is only counted by area and status, with no record, mark or
    position of its own: neither a record nor a gap in a list says which case it was."""
    if 'counted' in result:
        return result
    explore = result['kind'] == 'explore'
    listed, counted, screening = [], collections.Counter(), []
    for test in result['tests']:
        record = screen_case(test, areas, root) if explore else screen_test(result, test, areas, modules, root)
        withheld = record.pop('sensitive')
        if explore:
            screening.append((test, withheld))
        for area in covered_areas(test) if explore else [record['area']]:
            if withheld or (explore and record['status'] == 'pass'):
                counted[area, record['status']] += 1
            else:
                listed.append(record | {'area': area})
    # Neither set below depends on whether a case passed or failed.
    ran = {test['module'] for test in result['tests'] if result['kind'] == 'odoo' and test['status'] != 'skip'}
    explored = {test['requirement'] for test in result['tests'] if explore and test.get('requirement')
                and test['status'] != 'blocked' and not private_case(test, areas, root)}
    return {'source': result['source'], 'kind': result['kind'], 'outcome': result['outcome'], 'tests': listed,
            'counted': [{'area': area, 'status': status, 'count': count}
                        for (area, status), count in sorted(counted.items())],
            'modules': sorted(ran), 'explored': sorted(explored), **candidate_outcomes(screening)}


def totals(result: dict) -> collections.Counter:
    """The cases of a screened result by (area, status): those with a record and those only counted."""
    counts = collections.Counter((test['area'], test['status']) for test in result['tests'])
    counts.update({(row['area'], row['status']): row['count'] for row in result['counted']})
    return counts


def statuses(result: dict) -> collections.Counter:
    counts: collections.Counter = collections.Counter()
    for (_area, status), count in totals(result).items():
        counts[status] += count
    return counts


def valid(field: str, value) -> bool:
    return isinstance(value, str) and EVIDENCE[field].fullmatch(value) is not None


def test_evidence(result: dict, test: dict, scenarios: set[str], root: Path) -> dict:
    """The publishable part of a listed failed test: code identifiers and repository paths only."""
    found = {'source': result['source']}
    if result['kind'] == 'odoo':
        found |= {'file': test['file'], 'test': test['name']}
    elif (root / test['file']).is_file():
        found['file'] = test['file']
    found = {key: value for key, value in found.items() if valid(key, value)}
    if cited := sorted(scenarios & set(test.get('scenarios', []))):
        found['scenarios'] = cited
    return found


def findings_of(results: list[dict], areas: list[dict], modules: dict[str, str], scenarios: set[str],
                root: Path = ROOT) -> list[dict]:
    """One finding per specific failed test that may be named: a deterministic test (browser tests after a retry) or an
    explored case that failed twice. A failure that names no test is incomplete evidence, never a finding."""
    found: dict[str, dict] = {}
    pages = {area['id']: area['pages'] for area in areas}
    for result in (screened(result, areas, modules, root) for result in results):
        for test in result['tests']:
            if test['status'] != 'fail':
                continue
            if result['kind'] == 'explore':
                evidence = {key: test[key] for key in ('reason', 'account', 'case') if valid(key, test.get(key))}
                if test['path'] in pages.get(test['area'], ()):
                    evidence['path'] = test['path']
            else:
                evidence = test_evidence(result, test, scenarios, root)
            # Several accounts can hit one page: it is one finding.
            found.setdefault(test['ident'], {'fingerprint': test['ident'], 'area': test['area'], 'kind': result['kind'],
                                             'evidence': evidence, 'screen': SCREEN})
    return list(found.values())


def blocked_reason(result: dict) -> str:
    """Blocked cases in Arabic: a reason is named only for a case that has a record."""
    counts = statuses(result)
    named = collections.Counter(test['reason'] for test in result['tests'] if test['status'] == 'blocked')
    parts = [f'`{key}`: {count}' for key, count in sorted(named.items()) if valid('reason', key)]
    if unnamed := counts['blocked'] - sum(named.values()):
        parts.append(f'دون تفصيل: {unnamed}')
    return f'حالات استكشاف محجوبة لم تُنفَّذ: {counts["blocked"]} من {sum(counts.values())} ({"، ".join(parts)})'


def incomplete_sources(results: list[dict], expected: list[str], discovery: dict) -> dict[str, str]:
    """Every source of screened results whose evidence cannot count, with the reason in Arabic. Any entry makes the run
    red."""
    reported = {result['source'] for result in results}
    reasons = {source: 'لم تُنتج نتائج' for source in expected if source not in reported}
    for result in results:
        counts = statuses(result)
        explore = result['kind'] == 'explore'
        if result['outcome'] not in ('success', 'failure'):
            reason = 'المرحلة تُخطيت أو أُلغيت'
        elif explore and counts['blocked']:
            reason = blocked_reason(result)
        elif result['kind'] != 'stage' and not any(counts[status] for status in EXECUTED):
            reason = 'لم يُنفَّذ أي اختبار (تعذّر التجهيز أو تُخطي كل شيء)'
        elif explore and result['outcome'] == 'failure':
            reason = 'لم تكتمل كل حالات خطة الاستكشاف'
        elif counts['error']:
            reason = 'تعذّر تجهيز مجموعة اختبارات أو تحميلها'
        elif result['outcome'] == 'failure' and not counts['fail']:
            reason = 'انتهت المرحلة بفشل دون اختبار فاشل محدد'
        else:
            continue
        reasons[result['source']] = reason
    evidence = discovery.get('evidence') or {'reason': 'job_did_not_report', 'success': False}
    if not evidence.get('success'):
        code = evidence.get('reason')
        reasons['discover'] = f'تعذّر اكتشاف الحالات (`{code if valid("reason", code) else "unknown"}`)'
    return reasons


def describe(finding: dict) -> str:
    evidence = finding['evidence']
    parts = [evidence.get(key) for key in ('file', 'test', 'source', 'reason', 'path', 'case')]
    return ' '.join(part for part in parts if part) or finding['fingerprint']


def executed_index(results: list[dict]) -> dict[str, set]:
    """What ran today, under every name a register row may cite, from the tests that have a record."""
    index: dict[str, set] = collections.defaultdict(set)
    for result in results:
        if result['kind'] == 'explore':
            continue
        for test in result['tests']:
            if test['status'] not in EXECUTED:
                continue
            for key in test['cites']:
                index[key].add('fail' if test['status'] == 'fail' else 'pass')
    return index


@functools.cache
def repository_files(root: Path) -> frozenset[str]:
    listed = subprocess.run(['git', '-C', str(root), 'ls-files'], capture_output=True, text=True, check=True).stdout
    return frozenset(listed.splitlines())


@functools.cache
def repository_path(cited: str, root: Path) -> str | None:
    """The one repository file a row's citation names. A bare or partial name several files share names none."""
    files = repository_files(root)
    if cited in files:
        return cited
    matches = [file for file in files if file.endswith(f'/{cited}')]
    return matches[0] if len(matches) == 1 else None


def row_cites(row: dict, root: Path) -> set[str]:
    paths = {repository_path(found, root) for found in CITED_PATH.findall(row['text'])}
    methods = CITED_METHOD.findall(CITED_PATH.sub(' ', row['text']))
    return set(map(cite, {row['id'], *methods, *(path for path in paths if path)}))


def row_state(row: dict, index: dict[str, set], explored: set[str], root: Path = ROOT,
              unnamed: frozenset[str] = frozenset()) -> str:
    """UNNAMED are the areas with a failure that has no record."""
    if row['status'] in ('decision', 'gap', 'dropped'):
        return row['status']
    seen = set().union(*(index.get(key, set()) for key in row_cites(row, root)))
    # A private row reads the same passed or failed, so its label never points at a failure. Another row that failed is
    # still checked on its whole text before it is named.
    if seen and (row['area'] in SENSITIVE_AREAS or looks_sensitive(row['title'])):
        return 'withheld'
    if 'fail' in seen:
        return 'withheld' if looks_sensitive(row['text']) else 'failed'
    if seen:
        # A test that failed without a record may cite this row too, so no row of its area claims a pass.
        return 'withheld' if row['area'] in unnamed else 'evidence'
    if row['key'] in explored:
        return 'explored'
    return 'blocked' if re.search(r'(?i)needs? (a )?(provisioned tenant|live gateway|paid order)|exclusive phase|not built|'
                                  r'AI model key', row['text']) else 'not_run'


ROW_STATES = (('evidence', 'له دليل آلي اليوم'), ('failed', 'فشل دليله'), ('withheld', 'نُفّذ ولا تُنشر نتيجته'),
              ('explored', 'استكشاف فقط'), ('not_run', 'لا دليل منشور'), ('blocked', 'محجوب'), ('decision', 'ينتظر قرارًا'),
              ('gap', 'فجوة في المنتج'), ('dropped', 'ملغى'))
KIND_NAMES = {'platform': 'أساس المنصة', 'free': 'مضمّن مجانًا', 'separate': 'تطبيق يُفعَّل منفصلًا'}


def relevant_sources(area: dict, expected: list[str]) -> set[str]:
    wanted = set(area['sources']) | {s for s in expected if s.startswith(('web-', 'journeys', 'explore'))}
    if area['modules']:
        wanted |= {s for s in expected if s.startswith('odoo-')}
    return wanted & set(expected)


def area_status(failures: int, missing: set, executed: int, silent: list[str], open_rows: int) -> str:
    if failures:
        return '❌ فيه فشل مؤكد'
    if missing or silent:
        return '⚠️ غير مكتمل'
    if not executed:
        return '⚪ لم يُنفّذ'
    return '🟡 لا فشل فيما نُفّذ، والتغطية جزئية' if open_rows else '🟢 لا فشل فيما نُفّذ'


def table(header: list[str], rows: list[list]) -> str:
    lines = ['| ' + ' | '.join(header) + ' |', '|' + ' --- |' * len(header)]
    lines += ['| ' + ' | '.join(str(cell).replace('|', '/') for cell in row) + ' |' for row in rows]
    return '\n'.join(lines)


def build_report(results: list[dict], expected: list[str], discovery: dict, history: dict, run: int,
                 root: Path = ROOT, backlog: list[dict] = (), stored: dict | None = None) -> dict:
    areas = load_manifest(root)['areas']
    modules = module_areas(root)
    rows, outside = register_rows(root)
    results = [screened(result, areas, modules, root) for result in results]
    by_source = {result['source']: result for result in results}
    broken = {result['source'] for result in results if result['outcome'] == 'failure'}
    evidence = discovery.get('evidence') or {'reason': 'job_did_not_report', 'success': False}
    incomplete = incomplete_sources(results, expected, discovery)
    # Without the stored cases nothing permanent ran: the run cannot be green.
    if stored is not None and not stored.get('available'):
        code = stored.get('reason')
        incomplete['stored'] = f'تعذّر قراءة سجل الحالات الدائمة (`{code if valid("reason", code) else "missing"}`)'
    findings = findings_of(results, areas, modules, {row['id'] for row in rows}, root)

    explored = {requirement for result in results for requirement in result['explored']}
    # Failures without a record: the deterministic ones are named nowhere, so the register cannot tell which row they hit.
    unnamed = frozenset(row['area'] for result in results if result['kind'] != 'explore' for row in result['counted']
                        if row['status'] in ('fail', 'error'))
    index = executed_index(results)
    for row in rows:
        row['state'] = row_state(row, index, explored, root, unnamed)

    tallies: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for result in results:
        prefix = 'x_' if result['kind'] == 'explore' else ''
        for (area_id, status), count in totals(result).items():
            tallies[area_id][prefix + status] += count
    ran_modules = {module for result in results for module in result['modules']}

    catalog = [row for row in rows if row['state'] != 'dropped']
    summary = [
        f'# فحص ليوان اليومي (التشغيل {run})',
        'النتيجة تخص ما نُفّذ فعلًا على بيانات تجريبية. وجود السيناريو في السجل لا يعني أنه نُفّذ اليوم.',
        *(['**التشغيل غير مكتمل ولا يُعد نجاحًا.** راجع «مصادر لم تكتمل».'] if incomplete else []),
        '## استخدام اشتراك Claude',
        table(['البند', 'القيمة'], [[key, evidence[key]] for key in sorted(evidence) if evidence[key] is not None]),
        '## نتائج المجالات',
    ]
    area_rows = []
    for area in areas:
        tally = tallies[area['id']]
        sources = relevant_sources(area, expected)
        absent = sources & set(incomplete)
        owned = sorted(module for module, owner in modules.items() if owner == area['id'] and module in area['modules'])
        silent = [module for module in owned if module not in ran_modules and (root / 'odoo-addons' / module / 'tests').is_dir()]
        stage_passes = [s for s in area['sources'] if s in by_source and by_source[s]['outcome'] == 'success']
        open_rows = sum(row['area'] == area['id'] and row['state'] not in ('evidence', 'dropped') for row in rows)
        failures = sum(finding['area'] == area['id'] for finding in findings) + tally['fail'] + tally['x_fail']
        ran = tally['pass'] + tally['fail'] + tally['flaky'] + tally['x_pass'] + len(stage_passes)
        area_rows.append([
            area['name'], KIND_NAMES[area['kind']], area_status(failures, absent, ran, silent, open_rows),
            f'{tally["pass"]} / {tally["fail"]} / {tally["flaky"]} / {tally["skip"]}',
            f'{tally["x_pass"]} / {tally["x_fail"]} / {tally["x_review"]} / {tally["x_blocked"] + tally["x_flaky"]}',
        ])
    other = tallies[OTHER]
    area_rows.append(['خارج الأولويات (من المجموعات الكاملة)', '-', '-',
                      f'{other["pass"]} / {other["fail"]} / {other["flaky"]} / {other["skip"]}', '-'])
    summary.append(table(['المجال', 'الاستحقاق', 'الحالة', 'اختبارات: نجح / فشل / متذبذب / متخطى',
                          'استكشاف: سليم / فشل / للمراجعة / لم يكتمل'], area_rows))
    summary.append('## تغطية سجل السيناريوهات (منفصلة عن نتائج التنفيذ)')
    coverage_rows = []
    for area in areas:
        mine = [row for row in catalog if row['area'] == area['id']]
        counts = collections.Counter(row['state'] for row in mine)
        recorded = collections.Counter(row['status'] for row in mine)
        coverage_rows.append([
            area['name'], len(mine), *(counts[state] for state, _label in ROW_STATES if state != 'dropped'),
            f'{recorded["automated"] + recorded["covered"]} / {recorded["manual"] + recorded["pass"]}',
        ])
    summary.append(table(['المجال', 'صفوف السجل', *(label for state, label in ROW_STATES if state != 'dropped'),
                          'في السجل سابقًا: آلي / يدوي'], coverage_rows))
    summary.append('«له دليل آلي» يعني أن اختبارًا يذكره الصف نُفّذ ونجح، وقد لا يغطي كل خطوات الصف. '
                   f'صفوف خارج النطاق في الملفات نفسها: {outside}.')
    summary.append('## المتبقي في كل مجال')
    for area in areas:
        lines = [f'### {area["name"]}']
        for state, label in ROW_STATES:
            if state in ('evidence', 'dropped'):
                continue
            mine = [row for row in rows if row['area'] == area['id'] and row['state'] == state]
            if mine:
                names_of = '' if state == 'withheld' else ': ' + '، '.join(row['key'].split('#')[1] for row in mine)
                lines.append(f'- {label} ({len(mine)}){names_of}')
        lines += [f'- محجوب في هذه البيئة: {reason}' for reason in area['blocked']]
        summary.append('\n'.join(lines))

    summary.append('## الإخفاقات المؤكدة')
    names = {area['id']: area['name'] for area in areas}
    summary.append('\n'.join(f'- {names.get(f["area"], "خارج الأولويات")}: `{describe(f)}`'
                             for f in findings if 'case' not in f['evidence']) or 'لا يوجد ما يُنشر.')
    if regressions := [f for f in findings if 'case' in f['evidence']]:
        summary.append('## تراجعات في الحالات الدائمة\n' + '\n'.join(
            f'- {names.get(f["area"], "خارج الأولويات")}: `{describe(f)}`' for f in regressions))
    hidden = sum(row['count'] for result in results for row in result['counted'] if row['status'] == 'fail')
    if hidden:
        summary.append(f'- {hidden} إخفاق قد يمس الأمان. لا يُنشر له تفصيل ولا Issue؛ '
                       'راجع التشغيل وافتح Security Advisory خاصًا.')
    if incomplete or broken:
        summary.append('## مصادر لم تكتمل\n' + '\n'.join(
            f'- `{source}`: {incomplete.get(source, "انتهت بفشل")}' for source in sorted({*incomplete, *broken})))
    proposals = discovery.get('proposals') or []
    if proposals:
        summary.append('## مقترحات سيناريوهات جديدة (لم تُضف إلى السجل)\n' + table(
            ['المجال', 'المتطلب', 'البعد', 'المقترح', 'السبب', 'له خطوات قابلة للتنفيذ'],
            [[names[p['area']], p['requirement'], p['dimension'], p['title_ar'], p['why_ar'],
              'نعم' if p.get('executable') else 'لا'] for p in proposals]))
    explorations = [result for result in results if result['kind'] == 'explore']
    unsettled = ('review', 'blocked', 'flaky')
    shown = [[c['id'], names.get(c['area'], c['area']), c.get('requirement') or '-', c['status']]
             for result in explorations for c in result['tests'] if c['status'] in unsettled]
    withheld_cases = sum(row['count'] for result in explorations for row in result['counted']
                         if row['status'] in unsettled)
    if shown or withheld_cases:
        block = ['## حالات استكشاف غير محسومة (ليست نجاحًا ولا خللًا مؤكدًا)']
        if shown:
            block.append(table(['الحالة', 'المجال', 'المتطلب', 'النتيجة'], shown))
        if withheld_cases:
            block.append(f'حالات لا تُنشر تفاصيلها: {withheld_cases}')
        summary.append('\n'.join(block))

    coverage = ['# سجل السيناريوهات داخل النطاق', table(
        ['المجال', 'الملف', 'المعرف', 'العنوان', 'حالة اليوم', 'حالة السجل'],
        [[names[row['area']], row['file'], row['id'], row['title'],
          dict(ROW_STATES)[row['state']], row['status']] for row in rows])]

    # Every planned model case once all of them have a result, whatever each one ended with.
    finished = any(result['outcome'] == 'success' for result in explorations)
    # Only what can never be stored is remembered here. The report cannot know whether the store will take a storable
    # case, so it may be proposed again, and the stored cases deduplicate it.
    by_key = {row['key']: row for row in rows}
    marks = history['cases'] + [case['fingerprint'] for case in discovery.get('cases', [])
                                if finished and ineligibility(case, areas, by_key, root)]
    marks_proposals = history['proposals'] + [mark for p in proposals for mark in p['fingerprints']]
    # Every row the model was shown moves to the back of the queue, so the next run asks about the following ones.
    offered = discovery.get('offered', []) if evidence.get('success') else []
    asked = {**history['asked'], **dict.fromkeys(offered, run)}
    # Failures waiting for an issue go first, so a later run never starves them. The queue is screened again.
    waiting = {f['fingerprint']: {**f, 'carried': True} for f in backlog if publishable(f)}
    if dropped := len(backlog) - len(waiting):
        summary.append(f'أُسقط من قائمة انتظار الـ Issues بعد إعادة الفحص: {dropped}. لا تُنشر تفاصيله.')
    waiting.update({f['fingerprint']: f for f in findings if publishable(f)})
    return {
        'publish': list(waiting.values()),
        'summary': '\n\n'.join(summary) + '\n', 'coverage': '\n\n'.join(coverage) + '\n', 'findings': findings,
        'history': {'cases': marks[-HISTORY_LIMIT:], 'proposals': marks_proposals[-HISTORY_LIMIT:], 'asked': asked,
                    'backlog': list(waiting.values())},
        'failed': bool(findings or hidden or incomplete),
    }


def publishable(finding: dict) -> bool:
    """The findings file and the cached backlog are checked again right before anything becomes public."""
    evidence = finding.get('evidence')
    if finding.get('screen') != SCREEN or finding.get('kind') not in FINDING_KINDS or not isinstance(evidence, dict) \
            or not re.fullmatch(r'[0-9a-f]{16}', str(finding.get('fingerprint'))):
        return False
    # An issue has to say where the failed test or case is.
    if ('path' if finding['kind'] == 'explore' else 'file') not in evidence:
        return False
    if not all(all(valid('scenario', item) for item in value) if key == 'scenarios'
               else key in EVIDENCE and valid(key, value) for key, value in evidence.items()):
        return False
    return not (finding.get('area') in SENSITIVE_AREAS
                or looks_sensitive(*(evidence.get(key, '') for key in SCREENED_EVIDENCE)))


def reproduction(finding: dict) -> list[str]:
    kind, evidence = finding['kind'], finding['evidence']
    if kind == 'odoo':
        return [f'شغّل `npm run test:odoo -- --addons {evidence["file"].split("/")[-3]}` على قاعدة مؤقتة.',
                f'راجع `{evidence.get("test")}` في `{evidence["file"]}`.']
    if kind == 'explore' and 'case' in evidence:
        return [f'افتح سجل الحالات الدائمة للفحص اليومي وابحث عن الحالة `{evidence["case"]}`.',
                (f'على بيئة Odoo التجريبية نفّذ خطواتها بالحساب التجريبي من نوع `{evidence.get("account")}`، '
                 f'وراقب `{evidence["path"]}` (`{evidence.get("reason")}`).')]
    if kind == 'explore':
        return [f'جهّز بيئة Odoo التجريبية وادخل بالحساب التجريبي من نوع `{evidence.get("account")}`.',
                f'افتح `{evidence["path"]}` وراقب استجابات الخادم وأخطاء الصفحة (`{evidence.get("reason")}`).']
    runner = 'Playwright' if kind == 'playwright' else 'Vitest'
    run = (f'شغّل ملف الاختبار `{evidence["file"]}` محليًا بإعداد {runner} الخاص بمرحلة `{evidence.get("source")}` '
           'في `.github/workflows/daily-qa.yml`.')
    return [run, 'اعرف اسم الاختبار الفاشل من التشغيل المحلي؛ سجل التشغيل العام لا يطبع مخرجات الاختبارات.']


def issue_of(finding: dict, names: dict[str, str], run_url: str) -> tuple[str, str]:
    evidence = finding['evidence']
    app = names.get(finding['area'], 'الجودة')
    reference = finding['fingerprint'][:8]
    where = evidence.get('file') or evidence['path']
    what = 'تراجع في حالة دائمة' if 'case' in evidence else 'إخفاق مؤكد'
    title = f'[{app}] {what} في الفحص اليومي ({reference})'
    steps = '\n'.join(f'{number}. {step}' for number, step in enumerate(reproduction(finding), 1))
    seen = ('رُصد في تشغيل سابق وبقي ينتظر فتح Issue؛ رابط التشغيل أدناه هو تشغيل الفتح لا تشغيل الرصد.'
            if finding.get('carried') else 'رُصد في التشغيل المرتبط أدناه.')
    body = '\n\n'.join([
        f'**المشكلة**\n{what} من النوع `{finding["kind"]}` على بيانات تجريبية. {seen}',
        f'**خطوات الظهور**\n{steps}',
        '**المتوقع**\nينتهي الاختبار أو الصفحة بلا فشل.',
        f'**موضعها في الكود**\n`{where}`',
        f'**السيناريوهات**\n{"، ".join(evidence.get("scenarios", [])) or "لم يذكر الاختبار معرف سيناريو."}',
        f'**الدليل**\n`{describe(finding)}`\nالتشغيل: {run_url}\nلا تُنشر رسائل الخطأ ولا عناوين الاختبارات.',
        f'<!-- qa-daily:{finding["fingerprint"]} -->',
    ])
    return title, body


def run_quiet(command: list[str]) -> int:
    """Run a test stage without a word of its output in the public job log or summary: runners print failing titles,
    messages and server logs. Only the exit status is said; the screened results say the rest."""
    status = subprocess.run(command, env={**os.environ, 'GITHUB_STEP_SUMMARY': os.devnull}, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode
    print(f'{command[0]} exited with status {status}; its output is not published')
    return status if status >= 0 else 1


def gh(*args: str) -> str:
    return subprocess.run(['gh', *args], capture_output=True, text=True, check=True).stdout


def file_issues(findings: list[dict], run_url: str, names: dict[str, str], run_gh=gh) -> dict:
    """Open an issue for each public finding that has no open one, up to the limit; everything else stays unfiled."""
    public = list({f['fingerprint']: f for f in findings if publishable(f)}.values())
    filed = {'created': [], 'existing': [], 'unfiled': [], 'failed': False}
    if not public:
        return filed
    try:
        # Every open issue, not one label: triage may relabel an issue and it still counts.
        listed = json.loads(run_gh('issue', 'list', '--state', 'open', '--limit', '5000', '--json', 'body,url,author'))
        known = {mark: issue['url'] for issue in listed if (issue.get('author') or {}).get('login') in ISSUE_AUTHORS
                 for mark in MARKER.findall(issue.get('body') or '')}
        for finding in public:
            if url := known.get(finding['fingerprint']):
                filed['existing'].append((finding, url))
                continue
            if len(filed['created']) >= MAX_NEW_ISSUES:
                continue
            title, body = issue_of(finding, names, run_url)
            labels = [part for label in LABELS for part in ('--label', label)]
            url = run_gh('issue', 'create', '--title', title, *labels, '--body', body).strip()
            filed['created'].append((finding, url))
    except subprocess.CalledProcessError as error:
        # gh's own output is not repeated in a public log.
        print(f'gh failed with status {error.returncode}', file=sys.stderr)
        filed['failed'] = True
    done = {finding['fingerprint'] for finding, _url in filed['created'] + filed['existing']}
    filed['unfiled'] = [finding for finding in public if finding['fingerprint'] not in done]
    return filed


def filing_summary(filed: dict, names: dict[str, str]) -> str:
    def line(finding, url=None):
        text = f'- {names.get(finding["area"], "خارج الأولويات")}: `{describe(finding)}`'
        return f'{text} {url}' if url else text

    parts = ['## متابعة الإخفاقات في Issues']
    if filed['failed']:
        parts.append('تعذّر إكمال فتح الـ Issues عبر `gh`.')
    for key, label in (('created', 'فُتحت الآن'), ('existing', 'مفتوحة من قبل')):
        if filed[key]:
            parts.append(f'### {label} ({len(filed[key])})\n' + '\n'.join(line(*item) for item in filed[key]))
    if filed['unfiled']:
        parts.append(f'### لم تُفتح بعد، محفوظة للتشغيل القادم ({len(filed["unfiled"])})\n'
                     + '\n'.join(map(line, filed['unfiled'])))
    return '\n\n'.join(parts) + '\n'


def append_summary(report_dir: Path, text: str) -> None:
    """Add a later step's section to the report file and to the job summary."""
    report = report_dir / 'summary.md'
    targets = [report] if report.is_file() else []
    if step_summary := os.environ.get('GITHUB_STEP_SUMMARY'):
        targets.append(Path(step_summary))
    for target in targets:
        with target.open('a', encoding='utf-8') as stream:
            stream.write('\n' + text)
    print(text)


def record_filing(filed: dict, names: dict[str, str], findings_path: Path, history_path: Path) -> None:
    if history_path.is_file():
        write_json(history_path, {**read_optional(history_path), 'backlog': filed['unfiled']})
    append_summary(findings_path.parent, filing_summary(filed, names))


def read_optional(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('quiet').add_argument('argv', nargs=argparse.REMAINDER)
    collecting = commands.add_parser('collect')
    collecting.add_argument('source')
    collecting.add_argument('kind', choices=RESULT_KINDS)
    collecting.add_argument('--outcome', required=True)
    collecting.add_argument('--input', type=Path)
    collecting.add_argument('--out', type=Path, required=True)
    reporting = commands.add_parser('report')
    reporting.add_argument('--results', type=Path, required=True)
    reporting.add_argument('--expect', required=True)
    reporting.add_argument('--discovery', type=Path, required=True)
    reporting.add_argument('--history', type=Path, required=True)
    reporting.add_argument('--run', type=int, required=True)
    reporting.add_argument('--out', type=Path, required=True)
    reporting.add_argument('--stored', type=Path)
    filing = commands.add_parser('issues')
    filing.add_argument('--findings', type=Path, required=True)
    filing.add_argument('--run-url', required=True)
    filing.add_argument('--history', type=Path, default=Path('qa-history/history.json'))
    args = parser.parse_args(argv)
    if args.command == 'quiet':
        return run_quiet(args.argv)
    if args.command == 'collect':
        result = collect(args.source, args.kind, args.outcome, args.input)
        write_json(args.out / f'{args.source}.json', result)
        counts = ', '.join(f'{status} {count}' for status, count in sorted(statuses(result).items())) or 'no tests'
        print(f'{args.source}: outcome {args.outcome if args.outcome.isalpha() else "unknown"}; {counts}')
        return 0
    if args.command == 'issues':
        names = {area['id']: area['name'] for area in load_manifest()['areas']}
        filed = file_issues(json.loads(args.findings.read_text(encoding='utf-8')), args.run_url, names)
        record_filing(filed, names, args.findings, args.history)
        return 1 if filed['failed'] else 0
    results = [json.loads(path.read_text(encoding='utf-8')) for path in sorted(args.results.rglob('*.json'))]
    built = build_report(results, args.expect.split(','), read_optional(args.discovery), load_history(args.history), args.run,
                         backlog=read_optional(args.history).get('backlog', []),
                         stored=read_optional(args.stored) if args.stored else None)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / 'summary.md').write_text(built['summary'], encoding='utf-8')
    (args.out / 'coverage.md').write_text(built['coverage'], encoding='utf-8')
    write_json(args.out / 'findings.json', built['publish'])
    write_json(args.history, built['history'])
    return 1 if built['failed'] else 0


if __name__ == '__main__':
    sys.exit(main())
