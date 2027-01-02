# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Validation of the automation bodies (packages/contracts inbox automation schemas): every limit is checked here again."""
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import cache
from itertools import pairwise
from zoneinfo import available_timezones

from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import parse_positive_int
from odoo.addons.liwan_inbox.adapters import tiktok
from odoo.addons.liwan_inbox.controllers.helpers import (
    check_fields,
    find_agent,
    find_ids,
    find_one,
    get_channel,
    parse_ids,
    reject,
    require_team_module,
)
from odoo.addons.liwan_inbox.controllers.reply_parsing import (
    MAX_BODY,
    MAX_OPTION_ID,
    parse_commerce,
    parse_interactive,
    parse_list,
    parse_object,
    parse_string,
)
from odoo.addons.liwan_inbox.models.abstract_interactive import COMMERCE_TYPES
from odoo.addons.liwan_inbox.models.access_service import MANAGE_AUTOMATION
from odoo.addons.liwan_inbox.models.rule import (
    HOURS_CONDITIONS,
    MATCH_KINDS,
    PRIORITIES,
    LiwanInboxRule,
)

CLOCK = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$|^24:00$')
UTC_DATETIME = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
MAX_DAYS = 42
MAX_HOLIDAYS = 100
MAX_KEYWORDS = 50
MAX_KEYWORD = 128
MAX_RULE_TAGS = 20
MAX_FLOW_FIELD_KEY = 40
MAX_FLOW_ANSWER_VALUE = 200
MAX_FLOW_ANSWERS = 100
MAX_FLOW_ANSWER_CHOICES = 200
RULE_FIELDS = {
    'channel_id', 'name', 'active', 'match_kind', 'keywords', 'option_id', 'flow_id', 'flow_field_key',
    'flow_answer_value', 'hours', 'stop', 'reply', 'resolve', 'team_id', 'assignee_id', 'tag_ids', 'priority',
}
TEXT_MATCH_KINDS = ('contains', 'exact', 'starts_with')
# What only a WhatsApp customer sends: a submitted form and a cart.
WHATSAPP_MATCH_KINDS = ('flow', 'order')


def parse_bool(value, key):
    if not isinstance(value, bool):
        reject(f'{key} must be true or false', key)
    return value


def parse_int(value, key, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        reject(f'{key} must be a whole number from {low} to {high}', key)
    return value


def parse_choice(value, key, choices):
    if value not in dict(choices):
        reject(f'{key} must be one of {[name for name, _label in choices]}', key)
    return value


def parse_date(value, key):
    try:
        return date.fromisoformat(parse_string(value, key, 10, minimum=10)).isoformat()
    except ValueError:
        reject(f'{key} must be a date as YYYY-MM-DD', key)


@cache
def known_timezones():
    return available_timezones()


def check_no_overlap(days, key='days'):
    """422 when two ranges of the same weekday overlap (touching ranges are fine)."""
    ordered = sorted(days, key=lambda day: (day['weekday'], day['from']))
    for before, after in pairwise(ordered):
        if before['weekday'] == after['weekday'] and after['from'] < before['to']:
            reject('ranges of the same day must not overlap', key)


def parse_days(items, key):
    """The weekly ranges `{weekday, from, to}` of the contract (working hours `days`, agent shift `ranges`), none overlapping."""
    days = []
    for day in parse_list(items, key, 0, MAX_DAYS):
        day = parse_object(day, key, {'weekday', 'from', 'to'}, ('weekday', 'from', 'to'))
        start, end = (parse_string(day[name], name, 5) for name in ('from', 'to'))
        if not (CLOCK.match(start) and CLOCK.match(end)) or start >= end:
            reject(f'{key} need from and to as HH:MM, ending after they start', key)
        days.append({'weekday': parse_int(day['weekday'], 'weekday', 0, 6), 'from': start, 'to': end})
    check_no_overlap(days, key)
    return days


def parse_shifts(payload):
    """The agent's shift ranges of the PUT body `{ranges}`."""
    return parse_days(parse_object(payload, 'body', {'ranges'}, ('ranges',))['ranges'], 'ranges')


def parse_working_hours(value, key='working_hours'):
    """{timezone, days, holidays} of the contract."""
    value = parse_object(value, key, {'timezone', 'days', 'holidays'}, ('timezone', 'days', 'holidays'))
    zone = parse_string(value['timezone'], 'timezone', 64)
    if zone not in known_timezones():
        reject('timezone must be an IANA timezone name', 'timezone')
    days = parse_days(value['days'], 'days')
    holidays = []
    for holiday in parse_list(value['holidays'], 'holidays', 0, MAX_HOLIDAYS):
        holiday = parse_object(holiday, 'holidays', {'name', 'date_from', 'date_to'}, ('name', 'date_from', 'date_to'))
        start, end = parse_date(holiday['date_from'], 'date_from'), parse_date(holiday['date_to'], 'date_to')
        if start > end:
            reject('a holiday ends on or after its start', 'holidays')
        holidays.append({'name': parse_string(holiday['name'], 'name', 128), 'date_from': start, 'date_to': end})
    return {'timezone': zone, 'days': days, 'holidays': holidays}


def parse_content(value, key='content', channel=None):
    """Automatic content as model values: `{body}` for text, or the interactive fields (buttons, a list, a link or a form) or the commerce fields."""
    value = parse_object(value, key, {'body', 'interactive', 'commerce'})
    if len(value) != 1:
        reject(f'{key} carries exactly one of body, interactive, commerce', key)
    if 'body' in value:
        return {'body': parse_string(value['body'], 'body', MAX_BODY)}
    if 'commerce' in value and channel is not None and channel.kind == 'tiktok':
        reject('TikTok carries no product messages', 'commerce', 'inbox_tiktok_unsupported_kind')
    parsed = parse_interactive(value['interactive'], channel) if 'interactive' in value else parse_commerce(value['commerce'])
    parsed.pop('kind')
    return parsed


@dataclass
class ParsedAutomation:
    """The channel columns to write and the welcome/away content to store (a missing key is left alone, None removes)."""
    values: dict = field(default_factory=dict)
    contents: dict = field(default_factory=dict)


def parse_message_block(channel, payload, purpose, setting, low, high):
    """The `welcome` or `away` block: enabled, its repeat setting and its content (an enabled one needs content)."""
    block = parse_object(payload[purpose], purpose, {'enabled', setting, 'content'})
    values, contents = {}, {}
    if 'enabled' in block:
        values[f'{purpose}_enabled'] = parse_bool(block['enabled'], 'enabled')
    if setting in block:
        values[f'{purpose}_{setting}'] = parse_int(block[setting], setting, low, high)
    if 'content' in block:
        contents[purpose] = parse_content(block['content'], channel=channel) if block['content'] is not None else None
    content = contents.get(purpose)
    if channel.kind == 'tiktok' and purpose == 'welcome' and content is not None and (
        set(content) != {'body'} or len(content['body']) > tiktok.WELCOME_MAX
    ):
        reject('a TikTok welcome message is a text of at most 250 characters', 'welcome', 'inbox_tiktok_unsupported_kind')
    enabled = values.get(f'{purpose}_enabled', channel[f'{purpose}_enabled'])
    has_content = contents[purpose] is not None if purpose in contents else bool(channel._liwan_auto_message(purpose))
    if enabled and not has_content:
        reject(f'{purpose} needs content to be enabled', purpose)
    if values.get(f'{purpose}_enabled') and purpose not in contents:
        stored = channel._liwan_auto_message(purpose)
        request.env['liwan.inbox.message']._liwan_check_twilio_content(channel, stored._liwan_message_values())
    return values, contents


def parse_survey_block(payload):
    block = parse_object(payload['csat'], 'csat', {'enabled', 'question', 'good', 'neutral', 'bad'})
    values = {}
    if 'enabled' in block:
        values['csat_enabled'] = parse_bool(block['enabled'], 'enabled')
    for key, maximum in (('question', 1024), ('good', 20), ('neutral', 20), ('bad', 20)):
        if key in block:
            values[f'csat_{key}'] = parse_string(block[key], key, maximum)
    return values


def parse_automation(channel, payload):
    check_fields(payload, {'welcome', 'away', 'csat'})
    parsed = ParsedAutomation()
    for purpose, setting, low, high in (('welcome', 'idle_days', 0, 365), ('away', 'repeat_hours', 1, 168)):
        if purpose in payload:
            values, contents = parse_message_block(channel, payload, purpose, setting, low, high)
            parsed.values.update(values)
            parsed.contents.update(contents)
    if 'csat' in payload:
        parsed.values.update(parse_survey_block(payload))
    if channel.kind not in channel._liwan_open_kinds():
        check_closed_channel(channel, parsed)
    return parsed


def check_closed_channel(channel, parsed):
    """403 `feature_not_included` for a change to a channel whose module is off, except switching a TikTok welcome off.

    TikTok sends that welcome itself until it is told to stop. A stored value sent back is no change.
    """
    changed = {name: value for name, value in parsed.values.items() if channel[name] != value}
    for purpose, content in parsed.contents.items():
        stored = channel._liwan_auto_message(purpose)
        unchanged = content == {'body': stored.body} and not stored.interactive_type if stored else content is None
        if not unchanged:
            changed[purpose] = content
    if changed and not (channel.kind == 'tiktok' and changed == {'welcome_enabled': False}):
        channel._liwan_require_kind(channel.kind)


@dataclass
class ParsedRule:
    """A validated rule body: rule `values`, the keywords to store (None keeps them) and the reply (`set_reply`: store it)."""
    values: dict = field(default_factory=dict)
    keywords: list | None = None
    reply: dict | None = None
    set_reply: bool = False


def automation_channel(value):
    """A channel of the current company the caller automates; any other is a 422 naming channel_id."""
    try:
        channel = get_channel(parse_positive_int(value, 'channel_id'), MANAGE_AUTOMATION)
    except MissingError:
        reject('channel_id names a channel that does not exist', 'channel_id')
    if channel.owner_company_id != request.env.company:
        reject('channel_id names a channel of another company', 'channel_id')
    return channel


def rule_state(rule):
    """The facts of a stored rule that the shape and action checks need (a new rule has none)."""
    if not rule:
        return {
            'match_kind': None, 'keywords': [], 'option_id': None, 'flow_id': None,
            'flow_field_key': None, 'flow_answer_value': None, 'actions': set(),
        }
    actions = {name for name, present in (
        ('reply', rule.reply_ids), ('team', rule.team_id), ('assignee', rule.assignee_id),
        ('tags', rule.tag_ids), ('priority', rule.priority), ('resolve', rule.resolve),
    ) if present}
    return {
        'match_kind': rule.match_kind, 'keywords': rule.keyword_ids.mapped('value'),
        'option_id': rule.option_id or None, 'flow_id': rule.flow_id.id or None,
        'flow_field_key': rule.flow_field_key or None, 'flow_answer_value': rule.flow_answer_value or None,
        'actions': actions,
    }


def check_rule_state(state):
    """A text match needs keywords only, an option match an option id only, a form match a form only, and a rule does something."""
    kind, keywords, option_id, flow_id = state['match_kind'], state['keywords'], state['option_id'], state['flow_id']
    field_key, answer_value = state['flow_field_key'], state['flow_answer_value']
    if kind == 'option':
        valid = option_id is not None and not keywords and flow_id is None
    elif kind == 'flow':
        valid = flow_id is not None and not keywords and option_id is None
    elif kind in TEXT_MATCH_KINDS:
        valid = bool(keywords) and option_id is None and flow_id is None
    else:
        valid = not keywords and option_id is None and flow_id is None
    if not valid:
        reject('keywords go with contains, exact and starts_with; an option id goes with option; a form goes with flow', 'match_kind')
    if kind != 'flow':
        if field_key is not None:
            reject('flow_field_key is only allowed when match_kind is flow', 'flow_field_key')
        if answer_value is not None:
            reject('flow_answer_value is only allowed when match_kind is flow', 'flow_answer_value')
    elif field_key is not None or answer_value is not None:
        flow = request.env['liwan.inbox.flow'].browse(flow_id)
        problem = LiwanInboxRule._liwan_flow_condition_problem(flow, field_key, answer_value)
        if problem:
            reject(problem[1], problem[0])
    if not state['actions']:
        reject('a rule needs at least one action')


def parse_rule_references(payload, state, rule):
    """The channel, team, assignee and tag references of a rule body, as column values.

    Naming a team or an assignee other than the stored `rule`'s needs the team module.
    """
    values = {}
    if 'channel_id' in payload:
        values['channel_id'] = automation_channel(payload['channel_id']).id if payload['channel_id'] is not None else False
    if 'team_id' in payload:
        values['team_id'] = (
            find_one('liwan.inbox.team', payload['team_id'], 'team_id', request.env.company).id
            if payload['team_id'] is not None else False
        )
        require_team_module(values['team_id'], rule and rule.team_id.id)
    if 'assignee_id' in payload:
        values['assignee_id'] = find_agent(payload['assignee_id'], 'assignee_id') if payload['assignee_id'] is not None else False
        require_team_module(values['assignee_id'], rule and rule.assignee_id.id)
    if 'tag_ids' in payload:
        ids = parse_ids(payload['tag_ids'], 'tag_ids')
        if len(ids) > MAX_RULE_TAGS:
            reject(f'tag_ids holds at most {MAX_RULE_TAGS} tags', 'tag_ids')
        values['tag_ids'] = [(6, 0, find_ids('liwan.inbox.tag', ids, 'tag_ids', request.env.company).ids)]
    for name, key in (('team', 'team_id'), ('assignee', 'assignee_id'), ('tags', 'tag_ids')):
        if key in payload:
            state['actions'].discard(name)
            if values[key] and values[key] != [(6, 0, [])]:
                state['actions'].add(name)
    return values


def check_rule_flow(flow, channel_id, company):
    """The form of a rule belongs to the rule's company and, when the rule names a channel, to that channel."""
    if flow.company_id != company or (channel_id and flow.channel_id.id != channel_id):
        reject('flow_id names a form of another channel or company', 'flow_id')


def check_rule_tiktok(payload, state, rule):
    """422 when the body gives a rule of a TikTok channel a form or cart match, or moves a stored product reply to one."""
    if {'channel_id', 'match_kind'} & payload.keys() and state['match_kind'] in WHATSAPP_MATCH_KINDS:
        reject('a TikTok channel receives no forms or carts', 'match_kind')
    if rule and 'channel_id' in payload and 'reply' not in payload and rule.reply_ids.interactive_type in COMMERCE_TYPES:
        reject('TikTok carries no product messages', 'reply', 'inbox_tiktok_unsupported_kind')


def parse_rule(payload, rule=None):
    """The validated ParsedRule of a create (every field) or patch (any) body; `rule` is the stored rule of a patch."""
    check_fields(payload, RULE_FIELDS, required=RULE_FIELDS if rule is None else ())
    state = rule_state(rule)
    parsed = ParsedRule(values=parse_rule_references(payload, state, rule))
    values = parsed.values
    if 'name' in payload:
        values['name'] = parse_string(payload['name'], 'name', 128)
    for key in ('active', 'stop', 'resolve'):
        if key in payload:
            values[key] = parse_bool(payload[key], key)
    if 'match_kind' in payload:
        state['match_kind'] = values['match_kind'] = parse_choice(payload['match_kind'], 'match_kind', MATCH_KINDS)
    if 'hours' in payload:
        values['hours_condition'] = parse_choice(payload['hours'], 'hours', HOURS_CONDITIONS)
    if 'keywords' in payload:
        parsed.keywords = [
            parse_string(keyword, 'keywords', MAX_KEYWORD) for keyword in parse_list(payload['keywords'], 'keywords', 0, MAX_KEYWORDS)
        ]
        state['keywords'] = parsed.keywords
        values['keyword_ids'] = [(5, 0, 0), *((0, 0, {'value': keyword}) for keyword in parsed.keywords)]
    if 'option_id' in payload:
        state['option_id'] = parse_string(payload['option_id'], 'option_id', MAX_OPTION_ID, nullable=True)
        values['option_id'] = state['option_id'] or False
    channel_id = values.get('channel_id', rule.channel_id.id if rule else False)
    channel = request.env['liwan.inbox.channel'].browse(channel_id)
    for named in channel | rule.channel_id if rule else channel:
        named._liwan_require_kind(named.kind)
    if channel.kind == 'tiktok':
        check_rule_tiktok(payload, state, rule)
    if 'flow_id' in payload:
        flow = find_one('liwan.inbox.flow', payload['flow_id'], 'flow_id') if payload['flow_id'] is not None else None
        state['flow_id'] = flow.id if flow else None
        values['flow_id'] = flow.id if flow else False
    if state['flow_id']:
        company = rule.company_id if rule else channel.owner_company_id or request.env.company
        check_rule_flow(request.env['liwan.inbox.flow'].browse(state['flow_id']), channel_id, company)
    if 'flow_field_key' in payload:
        state['flow_field_key'] = parse_string(payload['flow_field_key'], 'flow_field_key', MAX_FLOW_FIELD_KEY, nullable=True)
        values['flow_field_key'] = state['flow_field_key'] or False
    if 'flow_answer_value' in payload:
        state['flow_answer_value'] = parse_string(payload['flow_answer_value'], 'flow_answer_value', MAX_FLOW_ANSWER_VALUE, nullable=True)
        values['flow_answer_value'] = state['flow_answer_value'] or False
    if 'priority' in payload:
        values['priority'] = parse_choice(payload['priority'], 'priority', PRIORITIES) if payload['priority'] is not None else False
        state['actions'].discard('priority')
        if values['priority']:
            state['actions'].add('priority')
    if 'resolve' in values:
        state['actions'].discard('resolve')
        if values['resolve']:
            state['actions'].add('resolve')
    if 'reply' in payload:
        parsed.set_reply = True
        parsed.reply = parse_content(payload['reply'], 'reply', channel or None) if payload['reply'] is not None else None
        state['actions'].discard('reply')
        if parsed.reply:
            state['actions'].add('reply')
    check_rule_state(state)
    return parsed


def _valid_flow_answer(answer):
    if isinstance(answer, bool):
        return True
    if isinstance(answer, str):
        return len(answer) <= MAX_BODY
    return (
        isinstance(answer, list)
        and len(answer) <= MAX_FLOW_ANSWER_CHOICES
        and all(isinstance(item, str) and 1 <= len(item) <= MAX_FLOW_ANSWER_VALUE for item in answer)
    )


def parse_flow_answers(value):
    """Optional `{field_key: bool | str | list[str]}` for dry-run form rules; None when omitted or null."""
    if value is None:
        return None
    if not isinstance(value, dict) or len(value) > MAX_FLOW_ANSWERS:
        reject(f'flow_answers must be an object with at most {MAX_FLOW_ANSWERS} entries', 'flow_answers')
    answers = {}
    for key, answer in value.items():
        if not isinstance(key, str) or not 1 <= len(key) <= MAX_FLOW_FIELD_KEY or key.strip() != key:
            reject(f'flow_answers keys must be non-empty trimmed strings of at most {MAX_FLOW_FIELD_KEY} characters', 'flow_answers')
        if not _valid_flow_answer(answer):
            reject('flow_answers values must be a boolean, string, or list of choice strings', 'flow_answers')
        answers[key] = answer
    return answers


def parse_test(payload):
    """The dry-run body: a channel, the text and/or chosen option, form (and optional answers), and the moment (UTC, default now)."""
    check_fields(
        payload,
        {'channel_id', 'text', 'option_id', 'flow_id', 'flow_answers', 'at'},
        required=('channel_id', 'text', 'option_id', 'flow_id', 'at'),
    )
    channel = automation_channel(payload['channel_id'])
    flow_id = find_one('liwan.inbox.flow', payload['flow_id'], 'flow_id').id if payload['flow_id'] is not None else None
    text = parse_string(payload['text'], 'text', MAX_BODY, minimum=0, nullable=True)
    option_id = parse_string(payload['option_id'], 'option_id', MAX_OPTION_ID, nullable=True)
    flow_answers = parse_flow_answers(payload.get('flow_answers'))
    at = payload['at']
    if at is not None and not (isinstance(at, str) and UTC_DATETIME.match(at)):
        reject('at must be a UTC time as YYYY-MM-DDTHH:MM:SSZ', 'at')
    return channel, text, option_id, flow_id, flow_answers, datetime.strptime(at, '%Y-%m-%dT%H:%M:%SZ') if at else None
