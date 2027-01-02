# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Daily QA stored cases: what Claude proposed, proved itself and now runs every day (e2e/daily-qa/README.md).

    python3 -B tools/daily_qa_cases.py load --out stored.json
    python3 -B tools/daily_qa_cases.py plan --discovery discovery.json --stored stored.json --out plan.json
    python3 -B tools/daily_qa_cases.py save --discovery discovery.json --stored stored.json --results DIR \\
        --report DIR --run-id N --attempt N

The store is one tracking issue the workflow opened, one comment per case. A comment is never edited: a change posts a
new one and deletes the old one. Only the workflow bot's unedited comments are read, and every case in them is validated
again against today's repository before it runs. Only declarative, non-sensitive cases are written, and what is written
never depends on a withheld outcome (tools/daily_qa_report.py).
"""
# ruff: noqa: T201 -- command-line evidence
from __future__ import annotations

import argparse
import collections
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

try:
    from daily_qa import (
        CASES_PER_AREA,
        PROPOSALS_PER_AREA,
        ROOT,
        current_rows,
        fingerprint,
        load_history,
        load_manifest,
        smoke_cases,
        valid_case,
        validate,
        write_json,
    )
    from daily_qa_report import (
        ISSUE_AUTHORS,
        append_summary,
        gh,
        ineligibility,
        read_optional,
        table,
        valid,
    )
except ModuleNotFoundError:  # imported as tools.daily_qa_cases
    from tools.daily_qa import (
        CASES_PER_AREA,
        PROPOSALS_PER_AREA,
        ROOT,
        current_rows,
        fingerprint,
        load_history,
        load_manifest,
        smoke_cases,
        valid_case,
        validate,
        write_json,
    )
    from tools.daily_qa_report import (
        ISSUE_AUTHORS,
        append_summary,
        gh,
        ineligibility,
        read_optional,
        table,
        valid,
    )

STORE_TITLE = 'سجل الحالات الدائمة للفحص اليومي'
STORE_MARKER = '<!-- qa-daily-cases:v1 -->'
CASE_MARKER = '<!-- qa-daily-case:v1 -->'
STORE_BODY = f"""{STORE_MARKER}
يملكه سير العمل `daily-qa`. كل تعليق منه حالة تصريحية على بيانات تجريبية: `pending` حتى تنجح في تشغيلين، ثم
`permanent` تعمل يوميًا. التعليقات المعدَّلة أو التي لم يكتبها البوت تُتجاهل. لإيقاف حالة احذف تعليقها."""
COMMENT = re.compile(CASE_MARKER + r'\n`[0-9a-f]{16}` (?:pending|permanent)\n```json\n(\{[^\n]*\})\n```')
# The token's own account: no user can register it.
BOT = ('Bot', 'github-actions[bot]')
STATES = ('pending', 'permanent')
FIELDS = ('account', 'area', 'expects', 'identity', 'requirement', 'runs', 'state', 'steps')
HEX = re.compile(r'[0-9a-f]{16}')
RUN_ID = re.compile(r'[0-9]{1,20}')
PROMOTION_RUNS = 2
# They bound the browser run: every stored case runs every day.
PERMANENT_LIMIT = 100
PENDING_LIMIT = 40
PENDING_DAYS = 14
GH_ERRORS = (subprocess.CalledProcessError, OSError, ValueError, KeyError, TypeError)
REASONS = {
    'weak': 'لا تثبت أكثر من فتح صفحة',
    'automated': 'للمتطلب اختبار آلي في السجل',
    'sensitive': 'حساسة',
    'unclean': 'لم تنجح نظيفة',
    'pending_limit': 'بلغ حد المنتظرة',
    'permanent_limit': 'بلغ حد الدائمة',
    'requirement_retired': 'المتطلب لم يعد قائمًا',
    'requirement_changed': 'تغيّر المتوقع في السجل',
    'permissions_changed': 'تغيّرت الصلاحيات المتوقعة',
    'no_longer_allowed': 'خطوة أو صفحة أو حساب لم يعد مسموحًا',
}


def expects_of(row: dict) -> str:
    return fingerprint(row['title'], row['expected'])


def context(root: Path) -> tuple[dict, dict]:
    return {area['id']: area for area in load_manifest(root)['areas']}, current_rows(root)


def check(entry: dict, areas: dict, rows: dict, root: Path) -> tuple[dict | None, str | None]:
    """A stored entry as today's runnable case, or why it is stale."""
    if entry['requirement'] not in rows:
        return None, 'requirement_retired'
    case = valid_case(entry, areas, rows, root)
    if case is None:
        return None, 'no_longer_allowed'
    if case['fingerprint'] != entry['identity']:
        return None, 'permissions_changed'
    if expects_of(rows[entry['requirement']]) != entry['expects']:
        return None, 'requirement_changed'
    if reason := ineligibility(case, list(areas.values()), rows, root):
        return None, reason
    source = 'regression' if entry['state'] == 'permanent' else 'pending'
    return case | {'source': source, 'id': f'{source}-{case["area"]}-{case["fingerprint"]}'}, None


def split_stored(entries: list[dict], areas: dict, rows: dict, root: Path) -> tuple[list, list, list]:
    """The one entry that counts for each behaviour with its runnable case, the other valid entries of a behaviour, and
    the stale ones with why. Requirements can share a behaviour: permanent wins, then the most runs, then the first
    requirement key."""
    active, redundant, stale = {}, [], []
    for entry in sorted(entries, key=lambda item: (item['state'] != 'permanent', -len(item['runs']), item['requirement'])):
        case, reason = check(entry, areas, rows, root)
        if case is None:
            stale.append((entry, reason))
        elif entry['identity'] in active:
            redundant.append(entry)
        else:
            active[entry['identity']] = (entry, case)
    ordered = sorted(active.values(), key=lambda pair: (pair[0]['state'] != 'permanent', pair[0]['identity']))
    return ordered, redundant, stale


def comment_of(entry: dict) -> str:
    data = json.dumps({key: entry[key] for key in FIELDS}, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return f'{CASE_MARKER}\n`{entry["identity"]}` {entry["state"]}\n```json\n{data}\n```'


def parse_entry(body: str) -> dict | None:
    found = COMMENT.fullmatch(body.replace('\r\n', '\n').strip())
    if not found:
        return None
    try:
        entry = json.loads(found.group(1))
    except ValueError:
        return None
    if not isinstance(entry, dict) or set(entry) != set(FIELDS):
        return None
    runs = entry['runs']
    if (not all(isinstance(entry[key], str) for key in ('account', 'area', 'expects', 'identity', 'requirement'))
            or entry['state'] not in STATES or not HEX.fullmatch(entry['identity']) or not isinstance(entry['steps'], list)
            or not isinstance(runs, list) or not all(isinstance(run, str) and RUN_ID.fullmatch(run) for run in runs)):
        return None
    promoted = len(set(runs)) >= PROMOTION_RUNS
    return entry if len(set(runs)) == len(runs) <= PROMOTION_RUNS and promoted == (entry['state'] == 'permanent') else None


def tracking_issue(run_gh) -> dict | None:
    """The workflow's own store, by author and marker: anyone can open an issue that carries the marker."""
    listed = json.loads(run_gh('issue', 'list', '--state', 'all', '--limit', '10000', '--json', 'number,url,body,author'))
    ours = [issue for issue in listed if (issue.get('author') or {}).get('login') in ISSUE_AUTHORS
            and (issue.get('body') or '').startswith(STORE_MARKER)]
    return min(ours, key=lambda issue: issue['number'], default=None)


def comments_of(number: int, run_gh) -> list[dict]:
    pages = json.loads(run_gh('api', '--paginate', '--slurp',
                              f'repos/{{owner}}/{{repo}}/issues/{number}/comments?per_page=100'))
    return [comment for page in pages for comment in page]


def read_store(run_gh=gh) -> dict:
    """The stored entries, or why they cannot be read. An unreadable store is never an empty one."""
    try:
        issue = tracking_issue(run_gh)
        comments = comments_of(issue['number'], run_gh) if issue else []
        entries, untrusted = [], 0
        for comment in comments:
            if not (comment['body'] or '').startswith(CASE_MARKER):
                continue
            author = comment['user'] or {}
            unedited = comment['updated_at'] == comment['created_at']
            entry = parse_entry(comment['body']) if (author.get('type'), author.get('login')) == BOT and unedited else None
            if entry is None:
                untrusted += 1
            else:
                entries.append(entry | {'comment': int(comment['id']), 'since': comment['created_at']})
    except subprocess.CalledProcessError:
        return {'available': False, 'reason': 'gh_failed'}
    except GH_ERRORS:
        return {'available': False, 'reason': 'invalid_response'}
    # A change that posted the new comment and failed to delete the old one leaves both: the furthest one counts.
    kept: dict[tuple, dict] = {}
    superseded = []
    for entry in sorted(entries, key=lambda item: (len(item['runs']), item['comment'])):
        key = (entry['identity'], entry['requirement'], entry['expects'])
        if key in kept:
            superseded.append(kept[key]['comment'])
        kept[key] = entry
    return {'available': True, 'number': issue and issue['number'], 'url': issue and issue['url'],
            'entries': list(kept.values()), 'superseded': superseded, 'untrusted': untrusted}


def compose(stored: dict, discovery: dict, root: Path = ROOT) -> dict:
    """Today's plan: the checked-in cases, every stored case that is still valid, then the model's new ones, each
    behaviour once. Stored cases run whether or not the model answered."""
    areas, rows = context(root)
    cases = smoke_cases(root)
    seen = {case['fingerprint'] for case in cases}
    counts: collections.Counter = collections.Counter()

    def add(case, kind):
        if case['fingerprint'] in seen:
            counts['duplicate'] += 1
        else:
            seen.add(case['fingerprint'])
            cases.append(case)
            counts[kind] += 1

    active, redundant, quarantined = split_stored(stored.get('entries') or [], areas, rows, root)
    for entry, case in active:
        add(case, f'replayed_{entry["state"]}')
    counts['duplicate'] += len(redundant)
    stale = [{'identity': None if reason == 'sensitive' else entry['identity'], 'reason': reason}
             for entry, reason in quarantined]
    raw = {'cases': [{key: case.get(key) for key in ('area', 'requirement', 'account', 'steps')}
                     for case in discovery.get('cases') or []]}
    kept = validate(raw, discovery.get('offered') or [], load_history(None), root,
                    per_area=CASES_PER_AREA + PROPOSALS_PER_AREA)
    for case in kept['cases']:
        add(case, 'new')
    for rejected in (discovery.get('rejected') or {}, kept['rejected']):
        for reason, count in rejected.items():
            counts['duplicate' if reason.startswith('duplicate') else 'rejected'] += count
    for case in cases:
        case['access'] = {page: verdicts[case['account']] for page, verdicts in areas[case['area']]['pages'].items()}
    return {'cases': cases, 'counts': dict(counts), 'stale': stale}


class Writer:
    """Comments on the tracking issue, opened on the first case there is to store."""

    def __init__(self, number: int | None, url: str | None, run_gh):
        self.number, self.url, self.run_gh = number, url, run_gh

    def post(self, entry: dict) -> None:
        if self.number is None:
            self.url = self.run_gh('issue', 'create', '--title', STORE_TITLE, '--body', STORE_BODY).strip()
            self.number = int(self.url.rsplit('/', 1)[1])
        self.run_gh('api', '-X', 'POST', f'repos/{{owner}}/{{repo}}/issues/{self.number}/comments',
                    '-f', f'body={comment_of(entry)}')

    def delete(self, comment: int) -> None:
        self.run_gh('api', '-X', 'DELETE', f'repos/{{owner}}/{{repo}}/issues/comments/{comment}')


def age_in_days(since: str, now: datetime.datetime) -> int:
    return (now - datetime.datetime.fromisoformat(since.replace('Z', '+00:00'))).days


def advance(writer: Writer, live: dict, plan: dict, explore: dict, run_id: str, now: datetime.datetime,
            saved: dict, root: Path) -> None:
    """Move every stored and new case on by what this run showed of it. A case without a clean or unclean outcome
    (blocked, or withheld with its area) stays as it was."""
    areas, rows = context(root)
    clean, unclean = set(explore.get('clean', [])), set(explore.get('unclean', []))
    for comment in live['superseded']:
        writer.delete(comment)
    active, redundant, _stale = split_stored(live['entries'], areas, rows, root)
    current = {entry['identity']: entry for entry, _case in active}
    for entry in current.values():
        saved[entry['state']] += 1
    # A second proven entry stays: it takes over if the counted one goes stale.
    for entry in redundant:
        if entry['state'] == 'pending':
            writer.delete(entry['comment'])
    for mark, entry in sorted(current.items()):
        if entry['state'] != 'pending' or run_id in entry['runs']:
            continue
        runs = [*entry['runs'], run_id]
        if mark in unclean:
            writer.delete(entry['comment'])
            saved['pending'] -= 1
            saved['dropped'] += 1
        elif mark in clean and len(runs) < PROMOTION_RUNS:
            writer.post(entry | {'runs': runs})
            writer.delete(entry['comment'])
        elif mark in clean and saved['permanent'] >= PERMANENT_LIMIT:
            saved['not_stored']['permanent_limit'] += 1
        elif mark in clean:
            writer.post(entry | {'runs': runs, 'state': 'permanent'})
            saved['permanent'] += 1
            saved['pending'] -= 1
            saved['promoted'] += 1
            writer.delete(entry['comment'])
        elif age_in_days(entry['since'], now) > PENDING_DAYS:
            writer.delete(entry['comment'])
            saved['pending'] -= 1
            saved['dropped'] += 1
    for case in plan['cases']:
        mark = case['fingerprint']
        if case['source'] != 'ai' or mark in current:
            continue
        if reason := ineligibility(case, list(areas.values()), rows, root):
            saved['not_stored'][reason] += 1
        elif mark not in clean:
            # Blocked and withheld cases are in neither set: only a clean run is a reason to store one.
            saved['not_stored']['unclean'] += 1
        elif saved['pending'] >= PENDING_LIMIT:
            saved['not_stored']['pending_limit'] += 1
        else:
            writer.post({'account': case['account'], 'area': case['area'], 'expects': expects_of(rows[case['requirement']]),
                         'identity': mark, 'requirement': case['requirement'], 'runs': [run_id],
                         'state': 'pending', 'steps': case['steps']})
            saved['pending'] += 1
            saved['added'] += 1


def save(plan: dict, explore: dict | None, run_id: str, attempt: int, now: datetime.datetime, run_gh=gh,
         root: Path = ROOT) -> dict:
    live = read_store(run_gh)
    saved = {'available': live['available'], 'reason': live.get('reason'), 'url': live.get('url'),
             'untrusted': live.get('untrusted', 0), 'failed': not live['available'], 'skipped': None, 'added': 0,
             'promoted': 0, 'dropped': 0, 'pending': 0, 'permanent': 0, 'not_stored': collections.Counter()}
    if not live['available']:
        return saved
    # A rerun repeats a run that already had its say: it never counts as another one.
    if attempt != 1:
        saved['skipped'] = 'rerun'
    elif not explore or explore.get('outcome') != 'success':
        saved['skipped'] = 'incomplete'
    else:
        writer = Writer(live['number'], live['url'], run_gh)
        try:
            advance(writer, live, plan, explore, run_id, now, saved, root)
        except GH_ERRORS:
            # gh's own output is not repeated in a public log.
            saved['failed'] = True
        saved['url'] = writer.url
    return saved


def summary_of(plan: dict, saved: dict) -> str:
    counts = plan['counts']
    rows = [
        ['حالات جديدة من Claude في خطة اليوم', counts.get('new', 0)],
        ['منتظرة في خطة اليوم', counts.get('replayed_pending', 0)],
        ['دائمة في خطة اليوم', counts.get('replayed_permanent', 0)],
        ['مكررة لم تُشغَّل مرتين', counts.get('duplicate', 0)],
        ['مقترحات أو حالات مرفوضة', counts.get('rejected', 0)],
        ['محفوظة متقادمة معزولة لا تعمل', len(plan['stale'])],
        ['تعليقات غير موثوقة متجاهلة', saved['untrusted']],
        ['أضيفت للانتظار الآن', saved['added']],
        ['رُقّيت إلى دائمة الآن', saved['promoted']],
        ['أُسقطت من الانتظار الآن', saved['dropped']],
    ]
    parts = ['## الحالات الدائمة', table(['البند', 'العدد'], rows)]
    if not saved['available']:
        code = saved['reason'] if valid('reason', saved['reason']) else 'unknown'
        parts.append(f'**تعذّرت قراءة السجل الدائم (`{code}`): لم يُغيَّر فيه شيء.**')
    else:
        parts.append(f'السجل الدائم: {saved["url"]}' if saved['url'] else 'لا يوجد سجل دائم بعد: لم تتأهل أي حالة.')
    if saved['failed'] and saved['available']:
        parts.append('**تعذّر إكمال الكتابة في السجل؛ ما بقي يُعاد في تشغيل لاحق.**')
    if saved['skipped']:
        parts.append({'rerun': 'إعادة تشغيل: لا تُحسب تشغيلًا ثانيًا ولا تغيّر السجل.',
                      'incomplete': 'لم يكتمل الاستكشاف: لا تتقدم أي حالة.'}[saved['skipped']])
    if saved['not_stored']:
        parts.append('لم تُحفظ: ' + '، '.join(f'{REASONS[key]}: {count}' for key, count in sorted(saved['not_stored'].items())))
    if plan['stale']:
        parts.append('### معزولة لأنها متقادمة (باقية في السجل)\n' + '\n'.join(
            f'- `{item["identity"] or "غير منشورة"}`: {REASONS[item["reason"]]}' for item in plan['stale']))
    parts.append(
        f'الحدود: {PERMANENT_LIMIT} دائمة و{PENDING_LIMIT} منتظرة، وتسقط المنتظرة بلا تقدم بعد {PENDING_DAYS} يومًا. '
        'لا تُحفظ الحالات الحساسة. مجال فيه نتيجة غير ناجحة محجوبة لا تتقدم حالاته في ذلك التشغيل. '
        'المقارنة بالسجل على مستوى الصف ومعرّف السلوك، لا المعنى.')
    return '\n\n'.join(parts) + '\n'


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    loading = commands.add_parser('load')
    loading.add_argument('--out', type=Path, required=True)
    planning = commands.add_parser('plan')
    planning.add_argument('--discovery', type=Path)
    planning.add_argument('--stored', type=Path)
    planning.add_argument('--out', type=Path, required=True)
    saving = commands.add_parser('save')
    saving.add_argument('--discovery', type=Path, required=True)
    saving.add_argument('--stored', type=Path, required=True)
    saving.add_argument('--results', type=Path, required=True)
    saving.add_argument('--report', type=Path, required=True)
    saving.add_argument('--run-id', required=True)
    saving.add_argument('--attempt', type=int, required=True)
    args = parser.parse_args(argv)
    if args.command == 'load':
        stored = read_store()
        write_json(args.out, stored)
        print(f'stored cases: {len(stored["entries"])}' if stored['available'] else f'stored cases: {stored["reason"]}')
        # An unreadable store turns the report red; the other cases still run.
        return 0
    stored = read_optional(args.stored) if args.stored else {}
    discovery = read_optional(args.discovery) if args.discovery else {}
    plan = compose(stored, discovery)
    if args.command == 'plan':
        write_json(args.out, {'cases': plan['cases']})
        print(f'plan: {len(plan["cases"])} cases; {json.dumps(plan["counts"], sort_keys=True)}')
        return 0
    results = [json.loads(path.read_text(encoding='utf-8')) for path in sorted(args.results.rglob('*.json'))]
    explore = next((result for result in results if result.get('kind') == 'explore'), None)
    if not RUN_ID.fullmatch(args.run_id):
        parser.error('--run-id is the numeric id of the workflow run')
    saved = save(plan, explore, args.run_id, args.attempt, datetime.datetime.now(datetime.timezone.utc))
    append_summary(args.report, summary_of(plan, saved))
    return 1 if saved['failed'] else 0


if __name__ == '__main__':
    sys.exit(main())
