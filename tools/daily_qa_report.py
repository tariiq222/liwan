# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Daily QA evidence: collect what each job executed, write the Arabic report and file one issue per confirmed failure.

    python3 -B tools/daily_qa_report.py collect SOURCE KIND --outcome success [--input DIR|FILE] --out DIR
    python3 -B tools/daily_qa_report.py report --results DIR --expect a,b --discovery FILE --history FILE --out DIR
    python3 -B tools/daily_qa_report.py issues --findings FILE --run-url URL [--history FILE]

The repository is public: results keep test identifiers and outcomes only (no messages, logs or traces), a failure that
touches access or isolation never becomes an issue, and what is published is a fixed template over validated code
identifiers: never a test title, exception or model text. Failures over the per-run limit stay in the history backlog.
"""
# ruff: noqa: T201 -- command-line evidence
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import subprocess
import sys
from pathlib import Path

try:
    from daily_qa import (
        ROOT,
        fingerprint,
        load_history,
        load_manifest,
        module_areas,
        register_rows,
        write_json,
    )
except ModuleNotFoundError:  # imported as tools.daily_qa_report
    from tools.daily_qa import (
        ROOT,
        fingerprint,
        load_history,
        load_manifest,
        module_areas,
        register_rows,
        write_json,
    )

# Existing repository labels only; this tool never creates one.
LABELS = ('bug', 'priority:P2', 'area:quality', 'state:triage')
# Only the workflow's own issues may mark a failure as filed: anyone can paste a marker into a public issue.
ISSUE_AUTHORS = ('app/github-actions', 'github-actions')
KINDS = ('odoo', 'playwright', 'vitest', 'explore', 'stage', 'discovery')
TEST_PATH = r'(?:apps|packages|odoo-addons|vendor/web-layer|vendor/odoo-addons)/[A-Za-z0-9_./\[\]-]+\.(?:py|ts|mjs|js)'
EVIDENCE = {
    'file': re.compile(TEST_PATH),
    'test': re.compile(r'[A-Za-z_]\w*\.[A-Za-z_]\w*'),
    'source': re.compile(r'[a-z][a-z0-9-]*'),
    'reason': re.compile(r'[a-z][a-z0-9_]*'),
    'path': re.compile(r'/[a-z0-9/-]*'),
    'account': re.compile(r'[a-z_]+'),
    'scenario': re.compile(r'[A-Z]{2,}-\d+[a-z]?'),
}
MARKER = re.compile(r'<!-- qa-daily:([0-9a-f]{16}) -->')
MAX_NEW_ISSUES = 10
HISTORY_LIMIT = 3000
OTHER = 'other'
# A failure matching this may be a security finding: the register keeps those out of public issues.
SENSITIVE = re.compile(r'(?i)perm|access|capabilit|role|auth|token|secret|password|passwd|login|sign.?in|otp|mfa|totp|csrf|'
                       r'xss|inject|isolat|tenant|branch|company|sudo|forbid|privat|leak|expos|invit|signature|session|'
                       r'scope|other.?user|cross|escalat|bypass|unauth|403|401|صلاح|عزل|دخول|دعوة|رمز|فرع')
SENSITIVE_AREAS = ('access', 'onboarding')
LOW_PRIVILEGE = ('anonymous', 'no_roles', 'reader')
SAFE_IDENT = re.compile(r'[^\w ./:\-\u0600-\u06FF]')
SOURCE_ROOTS = {'control-plane': '', 'vitest': '', 'playwright-web': 'apps/web/e2e/'}

ODOO_LOG = r'odoo\.addons\.(liwan_\w+)\.tests\.(\w+): '
ODOO_STARTED = re.compile(ODOO_LOG + r'Starting (\w+)\.(test\w*) \.\.\.')
ODOO_SKIPPED = re.compile(ODOO_LOG + r'skipped (\w+)\.(test\w*)')
ODOO_FAILED = re.compile(r' ERROR \S+ ' + ODOO_LOG + r'(?:FAIL|ERROR): (.*)$')
PLAYWRIGHT_STATUS = {'expected': 'pass', 'unexpected': 'fail', 'flaky': 'flaky', 'skipped': 'skip'}
VITEST_STATUS = {'passed': 'pass', 'failed': 'fail'}
OUTCOME_ERRORS = ('fail', 'error')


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
                name = re.search(r'(\w+)\.(test\w*)', rest.split('(')[0])
                case, method = name.groups() if name else ('setUpClass', 'setUpClass')
                status[module, file, case, method] = 'fail'
    return [{'module': module, 'file': f'{file}.py', 'name': f'{case}.{method}', 'status': value}
            for (module, file, case, method), value in sorted(status.items())]


def playwright_tests(report: dict, prefix: str) -> list[dict]:
    tests = []

    def walk(suite):
        for spec in suite.get('specs', []):
            for test in spec.get('tests', []):
                tests.append({'file': prefix + spec.get('file', ''), 'name': spec.get('title', ''),
                              'status': PLAYWRIGHT_STATUS.get(test.get('status'), 'skip')})
        for child in suite.get('suites', []):
            walk(child)

    for suite in report.get('suites', []):
        walk(suite)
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
            tests.append({'file': file, 'name': 'suite failed to load', 'status': 'fail'})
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
    return {'source': source, 'kind': kind, 'outcome': outcome, 'tests': tests}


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


def identifier(value: str) -> str:
    return ' '.join(SAFE_IDENT.sub(' ', value).split())[:160]


def valid(field: str, value) -> bool:
    return isinstance(value, str) and EVIDENCE[field].fullmatch(value) is not None


def test_evidence(result: dict, test: dict, scenarios: set[str], root: Path) -> dict:
    """The publishable part of a failed test. Titles are free text, so only code identifiers and repository paths pass."""
    if result['kind'] == 'odoo':
        module = test.get('module')
        base = 'vendor/odoo-addons' if (root / 'vendor/odoo-addons' / str(module)).is_dir() else 'odoo-addons'
        file = f'{base}/{module}/tests/{test["file"]}'
        found = {'file': file, 'test': test['name']}
    else:
        found = {'file': test['file']} if (root / test['file']).is_file() else {}
    found = {key: value for key, value in found.items() if valid(key, value)}
    if valid('source', result['source']):
        found['source'] = result['source']
    if cited := sorted(scenarios & set(re.findall(r'\b[A-Z]{2,}-\d+[a-z]?\b', test['name']))):
        found['scenarios'] = cited
    return found


def findings_of(results: list[dict], areas: list[dict], modules: dict[str, str], scenarios: set[str],
                root: Path = ROOT) -> list[dict]:
    """One finding per confirmed failure: a deterministic test that failed (browser tests after a retry), an explored
    case that failed twice on a server or page error, or a stage that failed with no test to name."""
    found: dict[str, dict] = {}
    pages = {area['id']: area['pages'] for area in areas}

    def add(area, kind, ident, evidence, sensitive=False):
        ident = identifier(ident)
        mark = fingerprint(kind, ident)
        found[mark] = {'fingerprint': mark, 'area': area, 'kind': kind, 'evidence': evidence,
                       # A stage finding names the suite only, so it says nothing about what failed.
                       'sensitive': kind != 'stage' and (sensitive or area in SENSITIVE_AREAS or bool(SENSITIVE.search(ident)))}

    for result in results:
        if result['kind'] == 'explore':
            for case in result['tests']:
                if case['status'] != 'fail':
                    continue
                evidence = {key: case[key] for key in ('reason', 'account') if valid(key, case.get(key))}
                if case['path'] in pages.get(case['area'], ()):
                    evidence['path'] = case['path']
                add(case['area'], 'explore', f'{case["reason"]} {case["path"]}', evidence, case['account'] in LOW_PRIVILEGE)
            continue
        failed = [test for test in result['tests'] if test['status'] == 'fail']
        for test in failed:
            add(area_of(result, test, areas, modules), result['kind'],
                f'{test.get("module", "")} {test["file"]}::{test["name"]}', test_evidence(result, test, scenarios, root))
        if result['outcome'] != 'success' and not failed:
            owner = next((area['id'] for area in areas if result['source'] in area['sources']), OTHER)
            add(owner, 'stage', result['source'],
                {'source': result['source']} if valid('source', result['source']) else {})
    return list(found.values())


def describe(finding: dict) -> str:
    evidence = finding['evidence']
    parts = [evidence.get(key) for key in ('file', 'test', 'source', 'reason', 'path')]
    return ' '.join(part for part in parts if part) or finding['fingerprint']


def executed_index(results: list[dict]) -> dict[str, set]:
    """What ran today, by every name a register row may cite: a test method, a test file, a scenario ID."""
    index: dict[str, set] = collections.defaultdict(set)
    for result in results:
        if result['kind'] == 'explore':
            continue
        for test in result['tests']:
            if test['status'] == 'skip':
                continue
            keys = {Path(test['file']).name, *re.findall(r'\b[A-Z]{2,}-\d+[a-z]?\b', test['name'])}
            if result['kind'] == 'odoo':
                keys.add(test['name'].split('.')[-1])
            for key in keys:
                index[key].add('fail' if test['status'] == 'fail' else 'pass')
    return index


def row_state(row: dict, index: dict[str, set], explored: set[str]) -> str:
    if row['status'] in ('decision', 'gap', 'dropped'):
        return row['status']
    cited = {row['id'], *re.findall(r'\btest_\w+(?:\.py)?\b', row['text']),
             *(Path(name).name for name in re.findall(r'[\w./-]+\.(?:spec|test)\.ts\b', row['text']))}
    seen = set().union(*(index.get(key, set()) for key in cited))
    if 'fail' in seen:
        return 'failed'
    if seen:
        return 'evidence'
    if row['key'] in explored:
        return 'explored'
    return 'blocked' if re.search(r'(?i)needs? (a )?(provisioned tenant|live gateway|paid order)|exclusive phase|not built|'
                                  r'AI model key', row['text']) else 'not_run'


ROW_STATES = (('evidence', 'له دليل آلي اليوم'), ('failed', 'فشل دليله'), ('explored', 'استكشاف فقط'),
              ('not_run', 'لم يُنفّذ'), ('blocked', 'محجوب'), ('decision', 'ينتظر قرارًا'), ('gap', 'فجوة في المنتج'),
              ('dropped', 'ملغى'))
WITHHELD = 'غير محسوم (لا تُنشر تفاصيله)'
KIND_NAMES = {'platform': 'أساس المنصة', 'free': 'مضمّن مجانًا', 'separate': 'تطبيق يُفعَّل منفصلًا'}


def withheld(row: dict) -> bool:
    """A failed row that reads like access or isolation is not named as failed in anything published."""
    return row['state'] == 'failed' and (row['area'] in SENSITIVE_AREAS or bool(SENSITIVE.search(row['text'])))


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
                 root: Path = ROOT, backlog: list[dict] = ()) -> dict:
    areas = load_manifest(root)['areas']
    modules = module_areas(root)
    rows, outside = register_rows(root)
    by_source = {result['source']: result for result in results}
    missing = [source for source in expected if source not in by_source]
    broken = {result['source'] for result in results if result['outcome'] != 'success'}
    evidence = discovery.get('evidence') or {'reason': 'job_did_not_report', 'success': False}
    findings = findings_of(results, areas, modules, {row['id'] for row in rows}, root)
    if not evidence.get('success'):
        reason = identifier(str(evidence.get('reason')))
        findings.append({'fingerprint': fingerprint('discovery', reason), 'area': OTHER, 'kind': 'discovery',
                         'evidence': {'reason': reason} if valid('reason', reason) else {}, 'sensitive': False})

    explored_cases = [case for result in results if result['kind'] == 'explore' for case in result['tests']]
    explored = {case['requirement'] for case in explored_cases if case['status'] == 'pass' and case.get('requirement')}
    index = executed_index(results)
    for row in rows:
        row['state'] = row_state(row, index, explored)

    tallies: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    ran_modules = set()
    for result in results:
        if result['kind'] == 'explore':
            for case in result['tests']:
                tallies[case['area']]['x_' + case['status']] += 1
            continue
        for test in result['tests']:
            tallies[area_of(result, test, areas, modules)][test['status']] += 1
            if result['kind'] == 'odoo' and test['status'] != 'skip':
                ran_modules.add(test['module'])

    catalog = [row for row in rows if row['state'] != 'dropped']
    summary = [
        f'# فحص ليوان اليومي (التشغيل {run})',
        'النتيجة تخص ما نُفّذ فعلًا على بيانات تجريبية. وجود السيناريو في السجل لا يعني أنه نُفّذ اليوم.',
        '## استخدام اشتراك Claude',
        table(['البند', 'القيمة'], [[key, evidence[key]] for key in sorted(evidence) if evidence[key] is not None]),
        '## نتائج المجالات',
    ]
    area_rows = []
    for area in areas:
        tally = tallies[area['id']]
        sources = relevant_sources(area, expected)
        absent = (sources & set(missing)) | {s for s in sources & broken if not by_source[s]['tests']}
        owned = sorted(module for module, owner in modules.items() if owner == area['id'] and module in area['modules'])
        silent = [module for module in owned if module not in ran_modules and (root / 'odoo-addons' / module / 'tests').is_dir()]
        stage_passes = [s for s in area['sources'] if s in by_source and by_source[s]['outcome'] == 'success']
        open_rows = sum(row['area'] == area['id'] and row['state'] not in ('evidence', 'dropped') for row in rows)
        failures = sum(finding['area'] == area['id'] for finding in findings)
        executed = tally['pass'] + tally['fail'] + tally['flaky'] + tally['x_pass'] + len(stage_passes)
        area_rows.append([
            area['name'], KIND_NAMES[area['kind']], area_status(failures, absent, executed, silent, open_rows),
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
            ids = [row['key'].split('#')[1] for row in mine if not withheld(row)]
            if ids:
                lines.append(f'- {label} ({len(ids)}): {"، ".join(ids)}')
            if hidden_rows := len(mine) - len(ids):
                lines.append(f'- {WITHHELD}: {hidden_rows}')
        lines += [f'- محجوب في هذه البيئة: {reason}' for reason in area['blocked']]
        summary.append('\n'.join(lines))

    summary.append('## الإخفاقات المؤكدة')
    names = {area['id']: area['name'] for area in areas}
    public = [f for f in findings if not f['sensitive']]
    hidden = sum(f['sensitive'] for f in findings)
    summary.append('\n'.join(f'- {names.get(f["area"], "خارج الأولويات")}: `{describe(f)}`' for f in public) or 'لا يوجد ما يُنشر.')
    if hidden:
        summary.append(f'- {hidden} إخفاق قد يمس الأمان. لا يُنشر له تفصيل ولا Issue؛ '
                       'راجع التشغيل وافتح Security Advisory خاصًا.')
    if missing or broken:
        summary.append('## مصادر لم تكتمل\n' + '\n'.join(
            f'- `{source}`: {"لم تُنتج نتائج" if source in missing else "انتهت بفشل"}' for source in sorted({*missing, *broken})))
    proposals = discovery.get('proposals') or []
    if proposals:
        summary.append('## مقترحات سيناريوهات جديدة (لم تُضف إلى السجل)\n' + table(
            ['المجال', 'المتطلب', 'البعد', 'المقترح', 'السبب'],
            [[names[p['area']], p['requirement'], p['dimension'], p['title_ar'], p['why_ar']] for p in proposals]))
    review = [case for case in explored_cases if case['status'] in ('review', 'blocked', 'flaky')]
    if review:
        summary.append('## حالات استكشاف غير محسومة (ليست نجاحًا ولا خللًا مؤكدًا)\n' + table(
            ['الحالة', 'المجال', 'المتطلب', 'النتيجة'],
            [[c['id'], names.get(c['area'], c['area']), c.get('requirement') or '-', c['status']] for c in review]))

    coverage = ['# سجل السيناريوهات داخل النطاق', table(
        ['المجال', 'الملف', 'المعرف', 'العنوان', 'حالة اليوم', 'حالة السجل'],
        [[names[row['area']], row['file'], row['id'], row['title'],
          WITHHELD if withheld(row) else dict(ROW_STATES)[row['state']], row['status']] for row in rows])]

    marks = history['cases'] + [case['fingerprint'] for case in explored_cases if case.get('source') == 'ai']
    marks_proposals = history['proposals'] + [mark for p in proposals for mark in p['fingerprints']]
    # Every row the model was shown moves to the back of the queue, so the next run asks about the following ones.
    offered = discovery.get('offered', []) if evidence.get('success') else []
    asked = {**history['asked'], **dict.fromkeys(offered, run)}
    # Failures waiting for an issue go first, so a later run never starves them.
    waiting = {f['fingerprint']: {**f, 'carried': True} for f in backlog}
    waiting.update({f['fingerprint']: f for f in public})
    return {
        'publish': list(waiting.values()),
        'summary': '\n\n'.join(summary) + '\n', 'coverage': '\n\n'.join(coverage) + '\n', 'findings': findings,
        'history': {'cases': marks[-HISTORY_LIMIT:], 'proposals': marks_proposals[-HISTORY_LIMIT:], 'asked': asked,
                    'backlog': list(waiting.values())},
        'failed': bool(findings or missing or broken),
    }


def publishable(finding: dict) -> bool:
    """The findings file and the cached backlog are checked again right before anything becomes public."""
    evidence = finding.get('evidence')
    if finding.get('sensitive') is not False or finding.get('kind') not in KINDS or not isinstance(evidence, dict) \
            or not re.fullmatch(r'[0-9a-f]{16}', str(finding.get('fingerprint'))):
        return False
    return all(all(valid('scenario', item) for item in value) if key == 'scenarios'
               else key in EVIDENCE and valid(key, value) for key, value in evidence.items())


def reproduction(finding: dict) -> list[str]:
    kind, evidence = finding['kind'], finding['evidence']
    file, source = evidence.get('file'), evidence.get('source')
    if kind == 'odoo' and file:
        return [f'شغّل `npm run test:odoo -- --addons {file.split("/")[-3]}` على قاعدة مؤقتة.',
                f'راجع `{evidence.get("test", "setUpClass")}` في `{file}`.']
    if kind in ('playwright', 'vitest') and file:
        runner = 'Playwright' if kind == 'playwright' else 'Vitest'
        return [f'شغّل ملف الاختبار `{file}` بإعداد {runner} الخاص بمرحلة `{source}` في `.github/workflows/daily-qa.yml`.',
                'اعرف اسم الاختبار الفاشل من سجل المرحلة في رابط التشغيل أدناه.']
    if kind == 'explore' and evidence.get('path'):
        return [f'جهّز بيئة Odoo التجريبية وادخل بالحساب التجريبي من نوع `{evidence.get("account")}`.',
                f'افتح `{evidence["path"]}` وراقب استجابات الخادم وأخطاء الصفحة (`{evidence.get("reason")}`).']
    if kind == 'discovery':
        return ['شغّل `daily-qa` يدويًا وراجع مهمة `discover`.']
    return ['افتح رابط التشغيل أدناه.', f'راجع المرحلة `{source or finding["fingerprint"]}` التي انتهت بفشل.']


def issue_of(finding: dict, names: dict[str, str], run_url: str) -> tuple[str, str]:
    evidence = finding['evidence']
    app = names.get(finding['area'], 'الجودة')
    reference = finding['fingerprint'][:8]
    where = evidence.get('file') or evidence.get('path') or evidence.get('source')
    title = f'[{app}] إخفاق مؤكد في الفحص اليومي ({reference})'
    steps = '\n'.join(f'{number}. {step}' for number, step in enumerate(reproduction(finding), 1))
    seen = ('رُصد في تشغيل سابق وبقي ينتظر فتح Issue؛ رابط التشغيل أدناه هو تشغيل الفتح لا تشغيل الرصد.'
            if finding.get('carried') else 'رُصد في التشغيل المرتبط أدناه.')
    body = '\n\n'.join([
        f'**المشكلة**\nإخفاق مؤكد من النوع `{finding["kind"]}` على بيانات تجريبية. {seen}',
        f'**خطوات الظهور**\n{steps}',
        '**المتوقع**\nينتهي الاختبار أو الصفحة بلا فشل.',
        f'**موضعها في الكود**\n`{where}`' if where else '**موضعها في الكود**\nغير محدد.',
        f'**السيناريوهات**\n{"، ".join(evidence.get("scenarios", [])) or "لم يذكر الاختبار معرف سيناريو."}',
        f'**الدليل**\n`{describe(finding)}`\nالتشغيل: {run_url}\nلا تُنشر رسائل الخطأ ولا عناوين الاختبارات.',
        f'<!-- qa-daily:{finding["fingerprint"]} -->',
    ])
    return title, body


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


def record_filing(filed: dict, names: dict[str, str], findings_path: Path, history_path: Path) -> None:
    if history_path.is_file():
        write_json(history_path, {**read_optional(history_path), 'backlog': filed['unfiled']})
    text = filing_summary(filed, names)
    report = findings_path.parent / 'summary.md'
    targets = [report] if report.is_file() else []
    if step_summary := os.environ.get('GITHUB_STEP_SUMMARY'):
        targets.append(Path(step_summary))
    for target in targets:
        with target.open('a', encoding='utf-8') as stream:
            stream.write('\n' + text)
    print(text)


def read_optional(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    collecting = commands.add_parser('collect')
    collecting.add_argument('source')
    collecting.add_argument('kind', choices=('odoo', 'playwright', 'vitest', 'explore', 'stage'))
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
    filing = commands.add_parser('issues')
    filing.add_argument('--findings', type=Path, required=True)
    filing.add_argument('--run-url', required=True)
    filing.add_argument('--history', type=Path, default=Path('qa-history/history.json'))
    args = parser.parse_args(argv)
    if args.command == 'collect':
        write_json(args.out / f'{args.source}.json', collect(args.source, args.kind, args.outcome, args.input))
        return 0
    if args.command == 'issues':
        names = {area['id']: area['name'] for area in load_manifest()['areas']}
        filed = file_issues(json.loads(args.findings.read_text(encoding='utf-8')), args.run_url, names)
        record_filing(filed, names, args.findings, args.history)
        return 1 if filed['failed'] else 0
    results = [json.loads(path.read_text(encoding='utf-8')) for path in sorted(args.results.rglob('*.json'))]
    built = build_report(results, args.expect.split(','), read_optional(args.discovery), load_history(args.history), args.run,
                         backlog=read_optional(args.history).get('backlog', []))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / 'summary.md').write_text(built['summary'], encoding='utf-8')
    (args.out / 'coverage.md').write_text(built['coverage'], encoding='utf-8')
    write_json(args.out / 'findings.json', built['publish'])
    write_json(args.history, built['history'])
    return 1 if built['failed'] else 0


if __name__ == '__main__':
    sys.exit(main())
