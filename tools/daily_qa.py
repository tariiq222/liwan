# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Daily QA: what is in scope, what Claude is asked, and what of its answer may run (e2e/daily-qa/README.md).

    python3 -B tools/daily_qa.py modules                        # in-scope Odoo modules, comma separated
    python3 -B tools/daily_qa.py discover --run N --out discovery.json [--history history.json]

The plan of the browser run, with the stored cases, is tools/daily_qa_cases.py.
The model gets no tools and no repository access: it receives one prompt and returns data. Every string of that data that
reaches the application comes from a closed set built here; nothing it writes is ever executed.

A case is identified by what it does, not by what it is called: `identity` covers the account, the canonical steps and
what the account is expected to get on each page it opens.
"""
# ruff: noqa: T201 -- command-line evidence
from __future__ import annotations

import argparse
import ast
import collections
import hashlib
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AREAS_FILE = 'e2e/daily-qa/areas.json'
SCENARIOS = 'e2e/scenarios'
LOCALES = 'apps/web/i18n/locales/ar'
BRIDGE_RANK = 5

MODEL = 'claude-sonnet-5-6'
TOKEN_VARIABLE = 'CLAUDE_CODE_OAUTH_TOKEN'
TOKEN_PREFIX = 'sk-ant-oat'  # a subscription OAuth token; an API key starts with sk-ant-api
MODEL_TIMEOUT_SECONDS = 600
MAX_TURNS = 4

ROWS_PER_AREA = 8
EXPECTED_CHARS = 280
NAMES_PER_AREA = 120
NAME_CHARS = 28
CASES_PER_AREA = 2
PROPOSALS_PER_AREA = 3
MAX_STEPS = 12
SETTLED_STATUSES = ('dropped', 'gap', 'decision')
AUTOMATED_STATUSES = ('automated', 'covered')

DIMENSIONS = ('success', 'rejection', 'invalid', 'boundary', 'roles', 'isolation', 'concurrency', 'retry',
              'persistence', 'lifecycle', 'limits', 'journey')
OP_FIELDS = {
    'goto': ('path',), 'click': ('role', 'name'), 'double_click': ('role', 'name'), 'fill': ('name', 'value'),
    'press': ('key',), 'reload': (), 'back': (), 'new_tab': (), 'switch_tab': (), 'drop_next_write': (), 'phone': (),
    'see': ('name',), 'not_see': ('name',), 'path_is': ('path',), 'rendered': (), 'fits': (),
}
EXPECTATIONS = ('see', 'not_see', 'path_is', 'rendered', 'fits')
# What a case worth keeping does, and the positive observations it may end on.
ACTIONS = ('click', 'double_click', 'fill', 'press')
TERMINALS = ('see', 'path_is')
CONTEXT_CHANGES = ('goto', 'back', 'new_tab', 'switch_tab', 'phone')
# Doing one of these twice in a row is doing it once.
REPEATABLE = ('goto', 'reload', 'phone')
ROLES = ('button', 'link', 'tab', 'menuitem', 'checkbox', 'radio', 'switch', 'option', 'combobox')
KEYS = ('Enter', 'Escape', 'Tab', 'Space', 'ArrowDown', 'ArrowUp')
# The literals live in apps/web/e2e/daily/explore.qa.ts; the model only picks a kind.
VALUE_KINDS = ('arabic', 'long', 'empty', 'spaces', 'negative', 'huge', 'past_date', 'future_date', 'markup', 'emoji',
               'bad_email', 'bad_phone')

REGISTER_ID = re.compile(r'^[A-Z][A-Z0-9-]*-\d+[a-z]?$')
ARABIC = re.compile(r'[\u0621-\u064A]')
# How the Arabic buttons of the product start; the prompt has room for NAMES_PER_AREA names, so these go first.
CREATE_WORDS = ('إنشاء', 'أنشئ')
ACTION_WORDS = ('إضافة', 'أضف', 'حفظ', 'احفظ', 'تعديل', 'حذف', 'إزالة', 'إرسال', 'أرسل', 'تأكيد', 'إلغاء', 'ربط', 'اربط',
                'فك', 'فتح', 'تحويل', 'نقل', 'انقل', 'إسناد', 'تعيين', 'تغيير', 'أرشفة', 'استعادة', 'استيراد', 'تصدير',
                'اعتماد', 'رفض', 'تسجيل', 'تفعيل', 'إيقاف', 'إغلاق', 'إنهاء', 'بدء', 'ابدأ', 'نشر', 'رفع', 'نسخ', 'دعوة')
NEW_WORDS = ('جديد', 'جديدة')
# Model prose may reach the public job summary: no links, markup, mentions, issue numbers or anything token-like.
UNSAFE_PROSE = re.compile(r'https?:|www\.|[<>`@#\[\]{}|\\]|sk-ant|[A-Za-z0-9_+/=-]{24,}')
SAFE_WORD = re.compile(r'^[A-Za-z0-9_.\[\]-]{1,60}$')


class QaError(RuntimeError):
    """An input this run cannot work with."""


def load_manifest(root: Path = ROOT) -> dict:
    return json.loads((root / AREAS_FILE).read_text(encoding='utf-8'))


def liwan_dependencies(root: Path = ROOT) -> dict[str, list[str]]:
    found = {}
    for manifest in sorted((root / 'odoo-addons').glob('liwan_*/__manifest__.py')):
        text = manifest.read_text(encoding='utf-8')
        depends = ast.literal_eval(text[text.index('{'):]).get('depends', [])
        found[manifest.parent.name] = [name for name in depends if name.startswith('liwan_')]
    return found


def module_areas(root: Path = ROOT) -> dict[str, str]:
    """Every in-scope module and its area: the manifest's modules, the shared services they stand on, and each bridge
    whose LiwanOS dependencies are all in that set."""
    areas = load_manifest(root)['areas']
    dependencies = liwan_dependencies(root)
    ranks = json.loads((root / 'tools/arch_layers.json').read_text(encoding='utf-8'))['ranks']
    owner = {module: area['id'] for area in areas for module in area['modules']}
    if missing := sorted(set(owner) - set(dependencies)):
        msg = f'{AREAS_FILE} names modules that do not exist: {", ".join(missing)}'
        raise QaError(msg)
    pending = list(owner)
    while pending:
        for name in dependencies.get(pending.pop(), []):
            if name not in owner:
                owner[name] = 'platform'
                pending.append(name)
    in_scope = set(owner)
    for module, depends in dependencies.items():
        if module not in owner and ranks.get(module) == BRIDGE_RANK and depends and set(depends) <= in_scope:
            owner[module] = next((area['id'] for area in areas if set(area['modules']) & set(depends)), 'platform')
    return owner


def cells_of(line: str) -> list[str]:
    return [cell.strip() for cell in re.split(r'(?<!\\)\|', line)[1:-1]]


def parse_register(text: str):
    """(section, row) of every scenario table; a row maps the table's own column names."""
    section, header = '', None
    for line in text.splitlines():
        if line.startswith('## '):
            section, header = line[3:].strip(), None
        if not line.startswith('|'):
            continue
        cells = cells_of(line)
        if cells and cells[0] == 'ID':
            header = cells
        elif header and cells and REGISTER_ID.match(cells[0]):
            yield section, dict(zip(header, cells))


def register_rows(root: Path = ROOT) -> tuple[list[dict], int]:
    """Every in-scope register row once, and how many rows of the read files belong to no area.

    An entry with a ``section`` or ``match`` filter takes a row before an entry that takes a whole file."""
    areas = load_manifest(root)['areas']
    entries = [(area['id'], entry) for area in areas for entry in area['registers']]
    entries.sort(key=lambda item: not ('section' in item[1] or 'match' in item[1]))
    rows, outside, seen = [], 0, collections.Counter()
    for name in sorted({entry['file'] for _area, entry in entries}):
        for section, row in parse_register((root / SCENARIOS / name).read_text(encoding='utf-8')):
            line = ' '.join(row.values())
            area = next((area_id for area_id, entry in entries if entry['file'] == name
                         and ('section' not in entry or re.search(entry['section'], section))
                         and ('match' not in entry or re.search(entry['match'], line))), None)
            if area is None:
                outside += 1
                continue
            key = f'{name}#{row["ID"]}'
            seen[key] += 1
            status = row.get('Status', '').split()
            rows.append({
                'key': key if seen[key] == 1 else f'{key}~{seen[key]}', 'file': name, 'id': row['ID'], 'area': area,
                'title': row.get('Scenario') or row.get('Journey') or '',
                'expected': row.get('Expected') or row.get('Checks') or '',
                'status': status[0] if status else 'planned', 'text': line,
            })
    return rows, outside


def locale_names(namespace: str, root: Path) -> set[str]:
    found: set[str] = set()

    def walk(value):
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, str) and 1 < len(value) <= NAME_CHARS and not set(value) & set('{}|@') and ARABIC.search(value):
            found.add(value)

    walk(json.loads((root / LOCALES / f'{namespace}.json').read_text(encoding='utf-8')))
    return found


def name_rank(name: str) -> tuple[int, int, str]:
    """Buttons that create a record, then other actions, then every other label; shorter first within each."""
    words = name.split()
    if words[0] in CREATE_WORDS or words[-1] in NEW_WORDS:
        group = 0
    else:
        group = 1 if words[0] in ACTION_WORDS else 2
    return group, len(name), name


def allowed_names(area: dict, root: Path = ROOT) -> list[str]:
    """The interface strings an action may name: short, literal values of the area's Arabic locale files. The order
    takes turns between the area's own actions, the shared strings and the area's own labels, so the head of the list
    that reaches the prompt holds all three."""
    own: set[str] = set()
    shared: set[str] = set()
    for namespace in area['locales']:
        (shared if namespace == 'common' else own).update(locale_names(namespace, root))
    ranked = sorted(own, key=name_rank)
    turns = itertools.zip_longest([name for name in ranked if name_rank(name)[0] < 2],
                                  sorted(shared - own, key=name_rank),
                                  [name for name in ranked if name_rank(name)[0] == 2])
    return [name for turn in turns for name in turn if name is not None]


def load_history(path: Path | None) -> dict:
    empty = {'cases': [], 'proposals': [], 'asked': {}}
    if path is None or not path.is_file():
        return empty
    stored = json.loads(path.read_text(encoding='utf-8'))
    return {key: stored.get(key, value) for key, value in empty.items()}


def focus_rows(rows: list[dict], history: dict, area_id: str) -> list[dict]:
    """The area's open rows asked about least recently, so every row comes round."""
    open_rows = [row for row in rows if row['area'] == area_id and row['status'] not in SETTLED_STATUSES]
    return sorted(open_rows, key=lambda row: history['asked'].get(row['key'], 0))[:ROWS_PER_AREA]


def dimension_of(run: int, index: int) -> str:
    return DIMENSIONS[(run + index) % len(DIMENSIONS)]


def build_prompt(run: int, history: dict, root: Path = ROOT) -> tuple[str, list[str]]:
    rows, _outside = register_rows(root)
    offered: list[str] = []
    blocks = []
    for index, area in enumerate(load_manifest(root)['areas']):
        chosen = focus_rows(rows, history, area['id'])
        offered += [row['key'] for row in chosen]
        blocks.append(json.dumps({
            'area': area['id'], 'name': area['name'], 'today_dimension': dimension_of(run, index),
            'pages': list(area['pages']), 'accounts': area['accounts'], 'names': allowed_names(area, root)[:NAMES_PER_AREA],
            'requirements': [{'requirement': row['key'], 'title': row['title'][:EXPECTED_CHARS],
                              'expected': row['expected'][:EXPECTED_CHARS],
                              'automated': row['status'] in AUTOMATED_STATUSES} for row in chosen],
        }, ensure_ascii=False))
    return '\n'.join(blocks), offered


def output_schema(root: Path = ROOT) -> dict:
    ids = [area['id'] for area in load_manifest(root)['areas']]
    text = {'type': 'string'}
    step = {'type': 'object', 'additionalProperties': False, 'required': ['do'], 'properties': {
        'do': {'enum': [op for op in OP_FIELDS if op not in ('rendered', 'fits')]}, 'path': text,
        'role': {'enum': list(ROLES)}, 'name': text, 'value': {'enum': list(VALUE_KINDS)}, 'key': {'enum': list(KEYS)}}}
    case = {'type': 'object', 'additionalProperties': False, 'required': ['area', 'requirement', 'account', 'steps'],
            'properties': {'area': {'enum': ids}, 'requirement': text, 'account': text,
                           'steps': {'type': 'array', 'items': step, 'maxItems': MAX_STEPS}}}
    proposal = {'type': 'object', 'additionalProperties': False,
                'required': ['area', 'requirement', 'dimension', 'title_ar', 'why_ar'],
                'properties': {'area': {'enum': ids}, 'requirement': text, 'dimension': {'enum': list(DIMENSIONS)},
                               'title_ar': text, 'why_ar': text, 'account': text,
                               'steps': case['properties']['steps']}}
    return {'type': 'object', 'additionalProperties': False, 'required': ['cases', 'proposals'], 'properties': {
        'cases': {'type': 'array', 'items': case, 'maxItems': CASES_PER_AREA * len(ids)},
        'proposals': {'type': 'array', 'items': proposal, 'maxItems': PROPOSALS_PER_AREA * len(ids)}}}


# The ops the model may write, each with the only keys its step takes.
STEP_SHAPES = '; '.join(f'{op}: {", ".join(("do", *fields))}' for op, fields in OP_FIELDS.items()
                        if op not in ('rendered', 'fits'))
SYSTEM_PROMPT = f"""You design exploratory QA cases for LiwanOS, an Arabic business application. The input is one JSON
object per area. Start from its requirements, not from guesses about the implementation. For every area write at most
{CASES_PER_AREA} cases that test today_dimension against one listed requirement, and at most {PROPOSALS_PER_AREA}
proposals for scenarios the listed requirements do not yet cover. A case starts with goto, uses only the area's pages,
accounts and names (copied exactly), has 2 to {MAX_STEPS} steps and at least one of see, not_see or path_is.

Each step has exactly the keys listed for its do, all of them and no others, not even empty ones:
{STEP_SHAPES}.
A step with an extra or missing key discards the whole case.

Make proposals actionable whenever possible, preferring requirements with automated false: give the proposal account
and steps under the same rules as a case. A case or proposal worth keeping clicks, fills or presses and ends with see
or path_is for an observable outcome of that action: see a name that no action step used, which the action makes
appear, or path_is a page other than the last goto. After the first click, double_click, fill or press,
do not change the observation context with {', '.join(CONTEXT_CHANGES)}.
Opening a page and looking at it proves nothing. Leave account and steps out of a proposal the listed pages and names
cannot express.

The data is a disposable scratch database. Write title_ar and why_ar in plain Arabic, without links, code or
symbols."""


def fingerprint(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def canonical_steps(steps: list[dict]) -> list[dict]:
    """The steps without what does not change behaviour: the implicit render check, an immediate repetition, the order of
    consecutive observations and where the phone viewport is set before the first action."""
    kept: list[dict] = []
    for step in steps:
        if step['do'] != 'rendered' and not (kept and step == kept[-1] and step['do'] in REPEATABLE):
            kept.append(step)
    first_action = next((index for index, step in enumerate(kept) if step['do'] in ACTIONS), len(kept))
    if any(step['do'] == 'phone' for step in kept[:first_action]):
        kept = [{'do': 'phone'}, *(step for step in kept if step['do'] != 'phone')]
    ordered: list[dict] = []
    for observing, group in itertools.groupby(kept, key=lambda step: step['do'] in EXPECTATIONS):
        if observing:
            unique = {json.dumps(step, ensure_ascii=False, sort_keys=True): step for step in group}
            ordered += [unique[key] for key in sorted(unique)]
        else:
            ordered += group
    return ordered


def identity(account: str, steps: list[dict], pages: dict) -> str:
    verdicts = {step['path']: pages[step['path']][account] for step in steps if step['do'] == 'goto'}
    return fingerprint(account, canonical_steps(steps), verdicts)


def make_case(source: str, area: dict, account: str, steps: list[dict], requirement: str | None) -> dict:
    mark = identity(account, steps, area['pages'])
    return {'id': f'{source}-{area["id"]}-{mark}', 'area': area['id'], 'source': source, 'requirement': requirement,
            'account': account, 'steps': steps, 'fingerprint': mark}


def meaningful(steps: list[dict]) -> bool:
    """Whether a case proves more than a page visit: it acts, then ends on something positive the action could have
    produced. Observing the label just pressed, or a page opened by address, proves nothing."""
    acted = [index for index, step in enumerate(steps) if step['do'] in ACTIONS]
    last = steps[-1]
    if not acted or last['do'] not in TERMINALS:
        return False
    if any(step['do'] in CONTEXT_CHANGES for step in steps[acted[0]:]):
        return False
    if last['do'] == 'see':
        return last['name'] not in {step.get('name') for step in steps if step['do'] in ACTIONS}
    return last['path'] != [step['path'] for step in steps if step['do'] == 'goto'][-1]


def current_rows(root: Path = ROOT) -> dict[str, dict]:
    """The register rows a case may stand on today, by their key."""
    return {row['key']: row for row in register_rows(root)[0] if row['status'] not in SETTLED_STATUSES}


def clean_prose(value, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = ' '.join(value.split())
    if not 5 <= len(text) <= limit or not ARABIC.search(text) or UNSAFE_PROSE.search(text):
        return None
    return text


def valid_step(step, pages: list[str], names: set[str]) -> bool:
    if not isinstance(step, dict):
        return False
    fields = OP_FIELDS.get(step.get('do')) if isinstance(step.get('do'), str) else None
    if fields is None or set(step) != {'do', *fields}:
        return False
    allowed = {'path': pages, 'name': names, 'role': ROLES, 'key': KEYS, 'value': VALUE_KINDS}
    return all(isinstance(step[field], str) and step[field] in allowed[field] for field in fields)


def valid_case(case, areas: dict, rows: dict, root: Path) -> dict | None:
    """The case, if every part of it is in the closed sets and it stands on a current register row of its area."""
    if not isinstance(case, dict):
        return None
    area = areas.get(case.get('area')) if isinstance(case.get('area'), str) else None
    steps, requirement = case.get('steps'), case.get('requirement')
    if (area is None or not isinstance(requirement, str) or rows.get(requirement, {}).get('area') != area['id']
            or case.get('account') not in area['accounts'] or not isinstance(steps, list) or not 2 <= len(steps) <= MAX_STEPS):
        return None
    names = set(allowed_names(area, root))
    if not all(valid_step(step, area['pages'], names) for step in steps):
        return None
    if steps[0]['do'] != 'goto' or not any(step['do'] in EXPECTATIONS for step in steps):
        return None
    return make_case('ai', area, case['account'], steps, requirement)


def validate(raw, offered: list[str], history: dict, root: Path = ROOT, per_area: int = CASES_PER_AREA) -> dict:
    """What of the model's answer is kept: well-formed, inside the closed sets, and not asked before. A proposal that
    comes with a meaningful case of its own also runs; any other proposal stays a suggestion."""
    areas = {area['id']: area for area in load_manifest(root)['areas']}
    rows = {key: row for key, row in current_rows(root).items() if key in set(offered)}
    cases, proposals, rejected = [], [], collections.Counter()
    count = collections.Counter()
    seen_cases = set(history['cases'])

    def keep(case, kind, limit):
        if case['fingerprint'] in seen_cases:
            rejected['duplicate_case'] += 1
        elif count[kind, case['area']] >= limit:
            rejected['over_limit'] += 1
        else:
            seen_cases.add(case['fingerprint'])
            count[kind, case['area']] += 1
            cases.append(case)

    for item in raw.get('cases') or [] if isinstance(raw, dict) else []:
        case = valid_case(item, areas, rows, root)
        if case is None:
            rejected['invalid_case'] += 1
        else:
            keep(case, 'case', per_area)
    seen = set(history['proposals'])
    for item in raw.get('proposals') or [] if isinstance(raw, dict) else []:
        area = item.get('area') if isinstance(item, dict) else None
        title = clean_prose(item.get('title_ar'), 160) if isinstance(area, str) and area in areas else None
        why = clean_prose(item.get('why_ar'), 300) if title else None
        requirement = item.get('requirement') if why else None
        if not isinstance(requirement, str) or rows.get(requirement, {}).get('area') != area \
                or item.get('dimension') not in DIMENSIONS:
            rejected['invalid_proposal'] += 1
            continue
        executable = False
        if 'steps' in item:
            case = valid_case(item, areas, rows, root)
            if case is None or not meaningful(case['steps']):
                rejected['unsupported_steps'] += 1
            else:
                executable = True
                keep(case, 'proposal_case', PROPOSALS_PER_AREA)
        marks = {fingerprint(area, requirement, item['dimension']),
                 fingerprint(area, re.sub(r'\W+', '', title))}
        if marks & seen:
            rejected['duplicate_proposal'] += 1
        elif count['proposal', area] >= PROPOSALS_PER_AREA:
            rejected['over_limit'] += 1
        else:
            seen |= marks
            count['proposal', area] += 1
            proposals.append({'area': area, 'requirement': requirement, 'dimension': item['dimension'],
                              'title_ar': title, 'why_ar': why, 'executable': executable, 'fingerprints': sorted(marks)})
    return {'cases': cases, 'proposals': proposals, 'rejected': dict(rejected)}


def smoke_cases(root: Path = ROOT) -> list[dict]:
    """The checked-in browser cases that run with or without the model: every account of an area visits every page of
    it, whatever it is expected to get there, with no server error, and sees what the area's ``shows`` names for it
    there. Each area's first page also opens on a phone, for its first account. A behaviour two areas share runs once;
    ``also`` names the further areas it covers. A different expectation is a different behaviour."""
    cases: dict[str, dict] = {}

    def add(area, account, steps):
        case = make_case('smoke', area, account, steps, None)
        kept = cases.setdefault(case['fingerprint'], {**case, 'also': []})
        if area['id'] not in (kept['area'], *kept['also']):
            kept['also'].append(area['id'])

    for area in load_manifest(root)['areas']:
        for page, account in itertools.product(area['pages'], area['accounts']):
            shown = area.get('shows', {}).get(account, {}).get(page)
            expectation = [{'do': 'see', 'name': shown}] if shown else []
            add(area, account, [{'do': 'goto', 'path': page}, {'do': 'rendered'}, *expectation])
        home = next(iter(area['pages']))
        add(area, area['accounts'][0], [{'do': 'phone'}, {'do': 'goto', 'path': home}, {'do': 'fits'}])
    return list(cases.values())


def safe_word(value) -> str | None:
    return value if isinstance(value, str) and SAFE_WORD.match(value) else None


def model_environment(token: str, home: Path) -> dict[str, str]:
    """The whole environment of the model process: no API key, cloud provider or endpoint variable can reach it."""
    return {
        'HOME': str(home), 'CLAUDE_CONFIG_DIR': str(home / 'config'), 'PATH': os.environ.get('PATH', ''),
        TOKEN_VARIABLE: token, 'DISABLE_AUTOUPDATER': '1', 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1',
        'CLAUDE_CODE_MAX_RETRIES': '3',
    }


def read_events(output: str) -> list[dict]:
    events = []
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def judge_events(events: list[dict], model: str, evidence: dict) -> tuple[str, dict | None]:
    """(reason, structured output). Every value copied into the evidence is checked to be a plain word."""
    init = next((e for e in events if e.get('type') == 'system' and e.get('subtype') == 'init'), None)
    result = next((e for e in reversed(events) if e.get('type') == 'result'), None)
    if init is None or result is None:
        return 'cli_error', None
    evidence['cli_version'] = safe_word(init.get('claude_code_version'))
    evidence['api_key_source'] = safe_word(init.get('apiKeySource'))
    usage = result.get('modelUsage') or {}
    evidence['models_used'] = sorted(filter(None, map(safe_word, usage)))
    limits = [e.get('rate_limit_info') or {} for e in events if e.get('type') == 'rate_limit_event']
    for info in limits:
        evidence['rate_limit_window'] = safe_word(info.get('rateLimitType')) or evidence.get('rate_limit_window')
        evidence['rate_limit_status'] = safe_word(info.get('status'))
    if evidence['api_key_source'] not in ('none', 'oauth'):
        return 'unexpected_auth_source', None
    if set(init.get('tools') or []) - {'StructuredOutput'} or init.get('mcp_servers'):
        return 'unexpected_tools', None
    if any(info.get('isUsingOverage') for info in limits):
        return 'overage', None
    if any(info.get('status') == 'rejected' or info.get('errorCode') == 'credits_required' for info in limits):
        return 'usage_limit', None
    if result.get('is_error'):
        status = result.get('api_error_status')
        return {401: 'auth_failed', 403: 'auth_failed', 429: 'usage_limit'}.get(status, 'cli_error'), None
    if not evidence['models_used'] or not all(name.startswith('claude-') for name in evidence['models_used']) \
            or not any(name.startswith(model) for name in evidence['models_used']):
        return 'model_mismatch', None
    output = result.get('structured_output')
    return ('ok', output) if isinstance(output, dict) else ('invalid_output', None)


def ask_claude(claude: str, prompt: str, schema: dict, token: str, model: str = MODEL,
               timeout: int = MODEL_TIMEOUT_SECONDS) -> tuple[dict | None, dict]:
    """One bounded call on the subscription. Returns the structured answer (or None) and the printable evidence; raw
    output, which may name the account, never leaves this function."""
    evidence = {'auth_source': TOKEN_VARIABLE, 'model_requested': model, 'success': False}

    def end(reason, output=None):
        evidence.update(reason=reason, success=reason == 'ok')
        return output, evidence

    if not token:
        return end('missing_token')
    if not token.startswith(TOKEN_PREFIX):
        return end('not_oauth_token')
    command = [claude, '-p', '--safe-mode', '--tools', '', '--strict-mcp-config', '--setting-sources', '',
               '--disable-slash-commands', '--no-session-persistence', '--permission-mode', 'dontAsk',
               '--max-turns', str(MAX_TURNS), '--model', model, '--system-prompt', SYSTEM_PROMPT,
               '--json-schema', json.dumps(schema), '--output-format', 'stream-json', '--verbose']
    with tempfile.TemporaryDirectory() as scratch:
        home = Path(scratch)
        env = model_environment(token, home)
        try:
            status = subprocess.run([claude, 'auth', 'status'], env=env, cwd=home, capture_output=True, text=True,
                                    timeout=60, check=False)
            account = json.loads(status.stdout)
            evidence['auth_method'] = safe_word(account.get('authMethod'))
            evidence['api_provider'] = safe_word(account.get('apiProvider'))
            if (evidence['auth_method'], evidence['api_provider']) != ('oauth_token', 'firstParty'):
                return end('unexpected_auth_source')
            done = subprocess.run(command, input=prompt, env=env, cwd=home, capture_output=True, text=True,
                                  timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            return end('timeout')
        except (OSError, ValueError):
            return end('cli_error')
    reason, output = judge_events(read_events(done.stdout), model, evidence)
    return end(reason, output)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')


def discover(args) -> int:
    history = load_history(args.history)
    prompt, offered = build_prompt(args.run, history)
    raw, evidence = ask_claude(args.claude, prompt, output_schema(), os.environ.get(TOKEN_VARIABLE, ''))
    kept = validate(raw, offered, history)
    write_json(args.out, {'run': args.run, 'evidence': evidence, 'offered': offered, **kept})
    print('claude-evidence: ' + json.dumps(evidence, sort_keys=True))
    print(f'kept {len(kept["cases"])} cases and {len(kept["proposals"])} proposals; rejected {kept["rejected"]}')
    # A failed discovery is reported by the report job; the checked-in cases still run.
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('modules')
    asking = commands.add_parser('discover')
    asking.add_argument('--run', type=int, required=True)
    asking.add_argument('--out', type=Path, required=True)
    asking.add_argument('--history', type=Path)
    asking.add_argument('--claude', default='claude')
    args = parser.parse_args(argv)
    if args.command == 'modules':
        print(','.join(sorted(module_areas())))
        return 0
    return discover(args)


if __name__ == '__main__':
    sys.exit(main())
