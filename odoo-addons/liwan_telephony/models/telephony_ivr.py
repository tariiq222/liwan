# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Structured immutable IVR snapshots, optimistic drafts and durable cell delivery."""
import hashlib
import json
import logging
import re
import time

from odoo import Command, api, fields, models
from odoo.exceptions import LockError
from odoo.modules.registry import Registry

from .feature_registry import EVENTS_FEATURE, IVR_FEATURE
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_telephony.serializers.telephony_ivr import (
    EMPTY_CONFIG,
    dump_ivr,
    dump_ivr_config,
)

_logger = logging.getLogger(__name__)
_IVR_TOKEN = object()
KEY_PATTERN = re.compile(r'^[a-zA-Z0-9_-]{1,48}$')
MAX_PAYLOAD_BYTES = 16 * 1024 * 1024
MAX_PENDING_ACTIVATIONS = 32
DEPENDENCY_BATCH_SIZE = 16
IVR_MODELS = frozenset({
    'liwan.telephony.ivr', 'liwan.telephony.ivr.snapshot', 'liwan.telephony.ivr.menu',
    'liwan.telephony.ivr.option', 'liwan.telephony.ivr.binding', 'liwan.telephony.prompt',
})


def invalid(message, field='draft'):
    raise ApiError(422, 'invalid', message, field=field)


def strict_keys(env, value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        invalid(env._('A complete IVR configuration with the documented fields is required.'))


def positive_id(env, value):
    if type(value) is not int or value <= 0:
        invalid(env._('References must be positive integer ids.'))
    return value


def lock_ivr_reference(records):
    try:
        records.lock_for_update(allow_referencing=True)
    except LockError as error:
        raise ApiError(409, 'conflict', records.env._('An IVR edit is in progress. Try again.')) from error


def owned(env, model, value):
    row = env[model].search([('id', '=', positive_id(env, value)), ('company_id', '=', env.company.id)], limit=1)
    if row:
        lock_ivr_reference(row)
        if 'active' in row._fields:
            row.invalidate_recordset(['active'])
    if not row or ('active' in row._fields and not row.active):
        invalid(env._('Every referenced recording and destination must be active and belong to this company.'))
    return row


def parse_destination(env, value, *, fallback=False):
    if not isinstance(value, dict):
        invalid(env._('Choose an internal queue or extension destination.'))
    kind = value.get('type')
    if kind == 'hangup' and fallback:
        strict_keys(env, value, {'type'})
        return {'destination_type': 'hangup'}
    if kind == 'menu' and not fallback:
        strict_keys(env, value, {'type', 'menuKey'})
        key = value['menuKey']
        if not isinstance(key, str) or not KEY_PATTERN.fullmatch(key):
            invalid(env._('Menu destinations must reference a menu in this configuration.'))
        return {'destination_type': 'menu', 'target_menu_key': key}
    if kind not in ('queue', 'extension'):
        invalid(env._('Choose an internal queue or extension destination.'))
    target_key = 'queueId' if kind == 'queue' else 'extensionId'
    strict_keys(env, value, {'type', target_key})
    target = owned(env, f'liwan.telephony.{kind}', value[target_key])
    if kind == 'queue' and not env['liwan.entitlement.service']._liwan_feature_included('telephony.queues'):
        invalid(env._('The selected queue requires the queues feature.'))
    return {'destination_type': kind, f'{kind}_id': target.id}


def validate_menu_graph(env, menus):
    by_key = {menu['key']: menu for menu in menus}
    visiting, depths = set(), {}

    def depth(key):
        if key in visiting:
            invalid(env._('Menu destinations must not contain cycles.'))
        if key not in by_key:
            invalid(env._('Menu destinations must reference a menu in this configuration.'))
        if key in depths:
            return depths[key]
        visiting.add(key)
        longest = 1
        for option in by_key[key]['options']:
            destination = option['destination']
            if destination['type'] == 'menu':
                longest = max(longest, 1 + depth(destination['menuKey']))
        visiting.remove(key)
        if longest > 5:
            invalid(env._('Menu paths may contain at most five menus, including the first menu.'))
        depths[key] = longest
        return longest

    for menu in menus:
        depth(menu['key'])


def parse_config(env, value):
    strict_keys(env, value, {'menus', 'bindings', 'closedPromptId'})
    menus, bindings = value['menus'], value['bindings']
    if not isinstance(menus, list) or len(menus) > 32 or not isinstance(bindings, list) or len(bindings) > 1000:
        invalid(env._('Use at most 32 menus and 1000 number bindings.'))
    keys, prompts, menu_values = set(), set(), []
    for menu in menus:
        strict_keys(env, menu, {'key', 'name', 'promptId', 'timeoutSeconds', 'attempts', 'options', 'fallback'})
        key, name = menu['key'], menu['name']
        if not isinstance(key, str) or not KEY_PATTERN.fullmatch(key) or key in keys:
            invalid(env._('Menu keys must be unique safe identifiers of at most 48 characters.'))
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            invalid(env._('Menu names must contain 1 to 80 characters.'))
        if type(menu['timeoutSeconds']) is not int or not 2 <= menu['timeoutSeconds'] <= 30 or type(menu['attempts']) is not int or not 1 <= menu['attempts'] <= 3:
            invalid(env._('Choose a timeout of 2 to 30 seconds and 1 to 3 total attempts.'))
        prompt = owned(env, 'liwan.telephony.prompt', menu['promptId'])
        keys.add(key)
        prompts.add(prompt.id)
        options = menu['options']
        if not isinstance(options, list) or not 1 <= len(options) <= 10:
            invalid(env._('Each menu needs 1 to 10 digit options.'))
        digits, option_values = set(), []
        for option in options:
            strict_keys(env, option, {'digit', 'destination'})
            digit = option['digit']
            if not isinstance(digit, str) or len(digit) != 1 or digit not in '0123456789' or digit in digits:
                invalid(env._('Menu digits must be unique digits from 0 to 9.'))
            digits.add(digit)
            option_values.append(Command.create({'digit': digit, **parse_destination(env, option['destination'])}))
        menu_values.append(Command.create({
            'key': key, 'name': name.strip(), 'prompt_id': prompt.id, 'timeout_seconds': menu['timeoutSeconds'],
            'attempts': menu['attempts'], 'option_ids': option_values, **parse_destination(env, menu['fallback'], fallback=True),
        }))
    validate_menu_graph(env, menus)
    closed = value['closedPromptId']
    if closed is not None:
        closed = owned(env, 'liwan.telephony.prompt', closed).id
        prompts.add(closed)
    if len(prompts) > 8:
        invalid(env._('An activation may use at most eight distinct recordings.'))
    seen, binding_values = set(), []
    for binding in bindings:
        strict_keys(env, binding, {'lineId', 'number', 'menuKey'})
        line = owned(env, 'liwan.telephony.line', binding['lineId'])
        number, key = binding['number'], binding['menuKey']
        if not isinstance(number, str) or (line.id, number) in seen or not isinstance(key, str) or key not in keys:
            invalid(env._('Each unique number binding must reference an existing menu.'))
        row = line.number_ids.filtered(lambda item: item.number == number)
        if row and row.destination_type == 'queue' and not env['liwan.entitlement.service']._liwan_feature_included('telephony.queues'):
            invalid(env._('The selected queue requires the queues feature.'))
        if not row or not row._liwan_agent_route():
            invalid(env._('The number must have an active direct destination on the selected company line before binding an IVR menu.'))
        seen.add((line.id, number))
        binding_values.append(Command.create({'number_id': row.id, 'menu_key': key}))
    return {'menu_ids': menu_values, 'binding_ids': binding_values, 'closed_prompt_id': closed or False}


def cell_destination(row):
    if row.destination_type == 'menu':
        return {'type': 'menu', 'target': row.target_menu_id.key}
    return {'type': row.destination_type, 'target': row.extension_id.number if row.destination_type == 'extension' else str(row.queue_id.id) if row.destination_type == 'queue' else None}


def lock_ivr_publications(records):
    """Serialize reference edits with first publication creation and existing publications."""
    records.env['liwan.telephony.routing.fence']._liwan_acquire(records.company_id)
    publications = records.env['liwan.telephony.ivr'].search([('company_id', 'in', records.company_id.ids)])
    publications._liwan_lock()


def guard_ivr_reference(records, kind):
    """All retained drafts/active/pending references are protected from removal."""
    lock_ivr_publications(records)
    if kind in ('extension', 'queue'):
        referenced = records.env['liwan.telephony.ivr.menu'].search_count([(f'{kind}_id', 'in', records.ids)]) or records.env['liwan.telephony.ivr.option'].search_count([(f'{kind}_id', 'in', records.ids)]) or records.env['liwan.telephony.ivr.binding'].search_count([(f'number_id.{kind}_id', 'in', records.ids)])
    elif kind == 'prompt':
        referenced = records.env['liwan.telephony.ivr.snapshot'].search_count([('closed_prompt_id', 'in', records.ids)]) or records.env['liwan.telephony.ivr.menu'].search_count([('prompt_id', 'in', records.ids)])
    elif kind == 'line':
        referenced = records.env['liwan.telephony.ivr.binding'].search_count([('number_id.line_id', 'in', records.ids)])
    else:
        referenced = records.env['liwan.telephony.ivr.binding'].search_count([('number_id', 'in', records.ids)])
    if referenced:
        invalid(records.env._('An IVR draft, active or pending configuration uses this destination or number. Change it first.'))


class LiwanOSTelephonyIvrMutation(models.AbstractModel):
    _name = 'liwan.telephony.ivr.mutation'
    _description = 'Private IVR mutation boundary'

    def _liwan_check_mutation(self):
        if self.env.context.get('_liwan_ivr_mutation') is not _IVR_TOKEN:
            raise ApiError(403, 'forbidden', self.env._('Use the IVR editor to change this configuration.'))

    @api.model_create_multi
    def create(self, vals_list):
        self._liwan_check_mutation()
        return super().create(vals_list)

    def write(self, vals):
        self._liwan_check_mutation()
        return super().write(vals)

    def unlink(self):
        self._liwan_check_mutation()
        return super().unlink()


class LiwanOSTelephonyRoutingFence(models.Model):
    _name = 'liwan.telephony.routing.fence'
    _inherit = 'liwan.telephony.ivr.mutation'
    _description = 'Company telephony routing mutation fence'
    _liwan_scope = 'tenant'

    company_id = fields.Many2one('res.company', required=True, ondelete='cascade', index=True)
    generation = fields.Integer(default=0, required=True)
    _company_unique = models.Constraint('UNIQUE(company_id)', 'Each company has one routing fence.')

    @api.model
    def _liwan_initialize(self, companies=None):
        if not self.env.is_system():
            raise ApiError(403, 'forbidden', self.env._('Use the IVR editor to change this configuration.'))
        companies = companies if companies is not None else self.env['res.company'].search([])
        existing = self.search([('company_id', 'in', companies.ids)]).company_id
        self.with_context(_liwan_ivr_mutation=_IVR_TOKEN).create([{'company_id': company.id} for company in companies - existing])

    @api.model
    def _liwan_acquire(self, companies):
        for company in companies.sorted('id'):
            fence = self.search([('company_id', '=', company.id)], limit=1)
            if not fence:
                raise ApiError(503, 'unavailable', self.env._('The telephony package is not configured for this company.'))
            lock_ivr_reference(fence)
            fence.invalidate_recordset(['generation'])
            fence.with_context(_liwan_ivr_mutation=_IVR_TOKEN).write({'generation': fence.generation + 1})
            fence.flush_recordset(['generation'])


class LiwanOSTelephonyIvr(models.Model):
    _name = 'liwan.telephony.ivr'
    _inherit = 'liwan.telephony.ivr.mutation'
    _description = 'Company IVR publication'
    _liwan_scope = 'company'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    revision = fields.Integer(default=0, required=True)
    cell_revision = fields.Char(default='0', required=True)
    dependency_cursor = fields.Integer(default=0)
    dependency_fingerprint = fields.Char()
    repair_dependencies = fields.Boolean(default=False)
    draft_id = fields.Many2one('liwan.telephony.ivr.snapshot', ondelete='restrict', check_company=True)
    active_id = fields.Many2one('liwan.telephony.ivr.snapshot', ondelete='restrict', check_company=True)
    pending_id = fields.Many2one('liwan.telephony.ivr.snapshot', ondelete='restrict', check_company=True)
    _company_unique = models.Constraint('UNIQUE(company_id)', 'Each company has one IVR publication.')

    @api.model
    def _liwan_current(self, *, create=False):
        if create:
            self.env['liwan.telephony.routing.fence']._liwan_acquire(self.env.company)
        row = self.search([('company_id', '=', self.env.company.id)], limit=1)
        if not row and create:
            row = self.with_context(_liwan_ivr_mutation=_IVR_TOKEN).create({})
        return row

    def _liwan_status(self):
        return dump_ivr(self)

    def _liwan_lock(self):
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise ApiError(409, 'conflict', self.env._('Another IVR edit is in progress. Try again.')) from error

    def _liwan_compare(self, revision):
        self.ensure_one()
        self.env['liwan.telephony.routing.fence']._liwan_acquire(self.company_id)
        self._liwan_lock()
        self.invalidate_recordset()
        if type(revision) is not int or revision < 0:
            raise ApiError(422, 'invalid', self.env._('revision must be a nonnegative integer.'), field='revision')
        if revision != self.revision:
            raise ApiError(409, 'conflict', self.env._('The IVR changed. Reload it before saving.'), field='revision')

    def _liwan_snapshot(self, config, *, values=None):
        values = parse_config(self.env, config) if values is None else values
        menu_values, options = [], {}
        for command in values['menu_ids']:
            menu = dict(command[2])
            options[menu['key']] = menu.pop('option_ids')
            menu_values.append(Command.create(menu))
        snapshot = self.env['liwan.telephony.ivr.snapshot'].with_context(_liwan_ivr_mutation=_IVR_TOKEN).create({
            'ivr_id': self.id, 'company_id': self.company_id.id, **values, 'menu_ids': menu_values,
        })
        # All menus exist before resolving forward references inside this immutable snapshot.
        menus = {menu.key: menu for menu in snapshot.menu_ids}
        option_values = []
        for key, commands in options.items():
            for command in commands:
                option = dict(command[2])
                if option['destination_type'] == 'menu':
                    option['target_menu_id'] = menus[option.pop('target_menu_key')].id
                option_values.append({'menu_id': menus[key].id, **option})
        self.env['liwan.telephony.ivr.option'].with_context(_liwan_ivr_mutation=_IVR_TOKEN).create(option_values)
        return snapshot

    def _liwan_save(self, revision, draft):
        self._liwan_compare(revision)
        values = parse_config(self.env, draft)
        if draft == (self.draft_id._liwan_dump() if self.draft_id else EMPTY_CONFIG):
            return self._liwan_status()
        if draft != EMPTY_CONFIG and self._liwan_unconfirmed_count() >= MAX_PENDING_ACTIVATIONS:
            invalid(self.env._('The pending activation limit is reached. Retry the pending activation or clear the draft before editing again.'))
        snapshot = self._liwan_snapshot(draft, values=values)
        self.with_context(_liwan_ivr_mutation=_IVR_TOKEN).write({'draft_id': snapshot.id, 'revision': self.revision + 1})
        self._liwan_prune()
        return self._liwan_status()

    def _liwan_activate(self, revision):
        self._liwan_compare(revision)
        # Revalidate references and entitlement, even if the draft was saved before a destination was changed.
        parse_config(self.env, self.draft_id._liwan_dump() if self.draft_id else EMPTY_CONFIG)
        snapshot = self.draft_id
        if not snapshot:
            snapshot = self._liwan_snapshot(EMPTY_CONFIG)
            self.with_context(_liwan_ivr_mutation=_IVR_TOKEN).write({'draft_id': snapshot.id})
        if self.pending_id != snapshot and not snapshot._liwan_empty() and self._liwan_unconfirmed_count() >= MAX_PENDING_ACTIVATIONS:
            invalid(self.env._('The pending activation limit is reached. Retry the pending activation or clear the draft before editing again.'))
        if self.pending_id != snapshot:
            self._liwan_stage(snapshot)
        self._liwan_queue_sync()
        return self._liwan_status()

    def _liwan_unconfirmed_count(self):
        return self.env['liwan.telephony.ivr.snapshot'].search_count([('ivr_id', '=', self.id), ('unconfirmed', '=', True)])

    def _liwan_stage(self, snapshot):
        snapshot.with_context(_liwan_ivr_mutation=_IVR_TOKEN).write({'unconfirmed': True})
        self.with_context(_liwan_ivr_mutation=_IVR_TOKEN).write({
            'pending_id': snapshot.id, 'cell_revision': str(max(time.time_ns() // 1000, int(self.cell_revision) + 1)),
            'revision': self.revision + 1, 'dependency_cursor': 0, 'dependency_fingerprint': False, 'repair_dependencies': False,
        })
        snapshot._liwan_payload(int(self.cell_revision))  # Refuse oversized snapshots before committing publication.

    def _liwan_prune(self):
        retained = (self.draft_id | self.active_id | self.pending_id).ids
        self.env['liwan.telephony.ivr.snapshot'].with_context(_liwan_ivr_mutation=_IVR_TOKEN).search([
            ('ivr_id', '=', self.id), ('id', 'not in', retained), ('unconfirmed', '=', False),
        ]).unlink()

    def _liwan_queue_sync(self, *, seed_dependencies=False):
        """A rolled-back publication never leaves Odoo; ack is durable in a new transaction after commit."""
        self.ensure_one()
        database, uid, record_id = self.env.cr.dbname, self.env.uid, self.id
        context = {**self.env.context, 'allowed_company_ids': [self.company_id.id]}
        context.pop('_liwan_ivr_mutation', None)

        def sync():
            try:
                with Registry(database).cursor() as cursor:
                    env = api.Environment(cursor, uid, context)
                    env['liwan.telephony.ivr'].browse(record_id)._liwan_sync(seed_dependencies=seed_dependencies)
                    cursor.commit()
            except Exception as error:  # noqa: BLE001 - a durable pending snapshot is retried by the cron after postcommit failure
                _logger.warning('IVR delivery remains pending in database %s: %s', database, type(error).__name__)

        self.env.cr.postcommit.add(sync)

    def _liwan_sync(self, *, seed_dependencies=False):
        """Hold the publication lock across delivery+ack; retries use exactly the same publication revision."""
        self.ensure_one()
        self._liwan_lock()
        self.invalidate_recordset()
        if not (self.pending_id or self.active_id):
            return
        if not self._liwan_snapshot_allowed(self.pending_id or self.active_id) and not (self.pending_id or self.active_id)._liwan_empty():
            self._liwan_stage(self._liwan_snapshot(EMPTY_CONFIG))
        snapshot = self.pending_id or self.active_id
        payload = snapshot._liwan_payload(int(self.cell_revision))
        delivering_snapshot = False
        try:
            if seed_dependencies and self.repair_dependencies and not self._liwan_seed_dependencies(snapshot):
                return
            delivering_snapshot = True
            answer = self.env['liwan.telephony.agent']._liwan_request('PUT', f'/routing/ivr/{self.company_id.id}', payload)
        except ApiError as error:
            if (delivering_snapshot and getattr(error.__cause__, 'code', None) == 422
                    and (not self.repair_dependencies or seed_dependencies)):
                self.with_context(_liwan_ivr_mutation=_IVR_TOKEN).write({'repair_dependencies': True, 'dependency_cursor': 0})
            _logger.warning('IVR delivery remains pending for company %s: %s', self.company_id.id, error.code)
            return
        # Equal revision confirms a lost response; strictly newer cell state never acknowledges this snapshot.
        if (type(answer.get('revision')) is not int or answer['revision'] != payload['revision']
                or type(answer.get('company_id')) is not int or answer['company_id'] != self.company_id.id
                or type(answer.get('applied')) is not bool):
            _logger.warning('IVR cell acknowledgement mismatch for company %s', self.company_id.id)
            return
        self.with_context(_liwan_ivr_mutation=_IVR_TOKEN).write({'repair_dependencies': False})
        if not self.pending_id:
            return  # An active replay repairs a restored cell or missing media without editing the draft token.
        self.with_context(_liwan_ivr_mutation=_IVR_TOKEN).write({'active_id': snapshot.id, 'pending_id': False})
        self.env['liwan.telephony.ivr.snapshot'].with_context(_liwan_ivr_mutation=_IVR_TOKEN).search([
            ('ivr_id', '=', self.id), ('unconfirmed', '=', True),
        ]).write({'unconfirmed': False})
        self._liwan_prune()

    def _liwan_seed_dependencies(self, snapshot):
        """Repair old/restored cell ownership in bounded background batches, never in the UI callback."""
        lines = snapshot.binding_ids.number_id.line_id
        queues = snapshot.menu_ids.queue_id | snapshot.menu_ids.option_ids.queue_id | lines.number_ids.queue_id
        hours = self.env['liwan.telephony.business.hours'].search([('company_id', '=', self.company_id.id)], limit=1)
        queues |= hours.closed_queue_id
        pending = queues
        while pending:
            discovered = pending.no_answer_queue_id - queues
            queues |= discovered
            pending = discovered
        extensions = (snapshot.menu_ids.extension_id | snapshot.menu_ids.option_ids.extension_id
                      | lines.number_ids.extension_id | hours.closed_extension_id
                      | queues.member_ids.extension_id | queues.no_answer_extension_id)
        dependencies = ([('extension', row) for row in extensions.sorted('id')]
                        + [('queue', row) for row in queues.sorted('id')]
                        + [('line', row) for row in lines.sorted('id')])
        fingerprint = hashlib.sha256(json.dumps([(kind, row.id, str(row.write_date)) for kind, row in dependencies]).encode()).hexdigest()
        cursor = self.dependency_cursor if self.dependency_fingerprint == fingerprint else 0
        agent = self.env['liwan.telephony.agent']
        for kind, row in dependencies[cursor:cursor + DEPENDENCY_BATCH_SIZE]:
            if kind == 'extension':
                path, body = f'/extensions/{row.number}', {'database': self.env.cr.dbname, 'company_id': row.company_id.id, 'active': bool(row.active)}
            elif kind == 'queue':
                path, body = f'/queues/{row.id}', row._liwan_agent_payload()
            else:
                path, body = f'/lines/{row.id}', row._liwan_agent_payload()
            agent._liwan_request('PUT', path, body)
            cursor += 1
            self.with_context(_liwan_ivr_mutation=_IVR_TOKEN).write({'dependency_cursor': cursor, 'dependency_fingerprint': fingerprint})
        return cursor == len(dependencies)

    @api.model
    def _liwan_feature_enabled(self):
        service = self.env['liwan.entitlement.service']
        return service._liwan_feature_included(EVENTS_FEATURE) and service._liwan_feature_included(IVR_FEATURE)

    def _liwan_snapshot_allowed(self, snapshot):
        if not self._liwan_feature_enabled():
            return False
        queue_ids = snapshot.menu_ids.queue_id | snapshot.menu_ids.option_ids.queue_id | snapshot.binding_ids.number_id.queue_id
        return not queue_ids or self.env['liwan.entitlement.service']._liwan_feature_included('telephony.queues')

    @api.model
    def _liwan_resync(self):
        """Withdraw the runtime menu when the feature goes away, without discarding the saved draft."""
        for row in self.search([]):
            row._liwan_lock()
            snapshot = row.pending_id or row.active_id
            if snapshot and not row._liwan_snapshot_allowed(snapshot) and not snapshot._liwan_empty():
                row._liwan_stage(row._liwan_snapshot(EMPTY_CONFIG))
            if row.pending_id or row.active_id:
                row._liwan_queue_sync(seed_dependencies=True)


class LiwanOSTelephonyIvrSnapshot(models.Model):
    _name = 'liwan.telephony.ivr.snapshot'
    _inherit = 'liwan.telephony.ivr.mutation'
    _description = 'Immutable IVR configuration snapshot'
    _liwan_scope = 'company'
    _check_company_auto = True

    ivr_id = fields.Many2one('liwan.telephony.ivr', required=True, ondelete='cascade', index=True, check_company=True)
    company_id = fields.Many2one('res.company', required=True, index=True)
    closed_prompt_id = fields.Many2one('liwan.telephony.prompt', ondelete='restrict', check_company=True)
    unconfirmed = fields.Boolean(default=False)
    menu_ids = fields.One2many('liwan.telephony.ivr.menu', 'snapshot_id')
    binding_ids = fields.One2many('liwan.telephony.ivr.binding', 'snapshot_id')

    def _liwan_empty(self):
        return not (self.menu_ids or self.binding_ids or self.closed_prompt_id)

    def _liwan_dump(self):
        return dump_ivr_config(self)

    def _liwan_payload(self, revision):
        self.ensure_one()
        prompts = self.menu_ids.prompt_id | self.closed_prompt_id
        payload = {
            'database': self.env.cr.dbname, 'revision': revision,
            'menus': [{
                'key': menu.key, 'prompt_id': menu.prompt_id.id, 'timeout_seconds': menu.timeout_seconds,
                'attempts': menu.attempts, 'options': [{'digit': option.digit, 'destination': cell_destination(option)} for option in menu.option_ids],
                'fallback': cell_destination(menu),
            } for menu in self.menu_ids],
            'bindings': [{'line_id': row.number_id.line_id.id, 'did': row.number_id.number, 'menu_key': row.menu_key} for row in self.binding_ids],
            'closed_prompt_id': self.closed_prompt_id.id or None,
            'prompts': [{'id': prompt.id, 'content_base64': prompt.with_context(bin_size=False).content.decode('ascii')} for prompt in prompts],
        }
        if len(prompts) > 8 or len(json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()) > MAX_PAYLOAD_BYTES:
            invalid(self.env._('The activation exceeds eight recordings or the 16 MiB routing limit.'))
        return payload


class LiwanOSTelephonyIvrDestination(models.AbstractModel):
    _name = 'liwan.telephony.ivr.destination'
    _description = 'IVR internal destination'

    destination_type = fields.Selection([('extension', 'Extension'), ('queue', 'Queue'), ('hangup', 'Hang up')], required=True)
    extension_id = fields.Many2one('liwan.telephony.extension', ondelete='restrict', check_company=True)
    queue_id = fields.Many2one('liwan.telephony.queue', ondelete='restrict', check_company=True)
    _target_matches_type = models.Constraint(
        "CHECK((extension_id IS NOT NULL) = (destination_type = 'extension') AND (queue_id IS NOT NULL) = (destination_type = 'queue'))",
        'An IVR destination has exactly the target named by its type.',
    )


class LiwanOSTelephonyIvrMenu(models.Model):
    _name = 'liwan.telephony.ivr.menu'
    _inherit = ['liwan.telephony.ivr.mutation', 'liwan.telephony.ivr.destination']
    _description = 'IVR menu'
    _liwan_scope = 'company'
    _check_company_auto = True
    _order = 'id'

    snapshot_id = fields.Many2one('liwan.telephony.ivr.snapshot', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='snapshot_id.company_id', store=True, index=True)
    key = fields.Char(required=True)
    name = fields.Char(required=True)
    prompt_id = fields.Many2one('liwan.telephony.prompt', required=True, ondelete='restrict', check_company=True)
    timeout_seconds = fields.Integer(required=True)
    attempts = fields.Integer(required=True)
    option_ids = fields.One2many('liwan.telephony.ivr.option', 'menu_id')
    _key_unique = models.Constraint('UNIQUE(snapshot_id, key)', 'Menu keys are unique in a configuration.')
    _bounds = models.Constraint('CHECK(timeout_seconds BETWEEN 2 AND 30 AND attempts BETWEEN 1 AND 3)', 'Invalid menu timeout or attempts.')


class LiwanOSTelephonyIvrOption(models.Model):
    _name = 'liwan.telephony.ivr.option'
    _inherit = ['liwan.telephony.ivr.mutation', 'liwan.telephony.ivr.destination']
    _description = 'IVR menu digit option'
    _liwan_scope = 'company'
    _check_company_auto = True
    _order = 'digit'

    menu_id = fields.Many2one('liwan.telephony.ivr.menu', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='menu_id.company_id', store=True, index=True)
    destination_type = fields.Selection(selection_add=[('menu', 'Menu')], ondelete={'menu': 'cascade'})
    target_menu_id = fields.Many2one('liwan.telephony.ivr.menu', ondelete='cascade', check_company=True, index=True)
    digit = fields.Char(required=True)
    _menu_target_matches_type = models.Constraint(
        "CHECK((target_menu_id IS NOT NULL) = (destination_type = 'menu'))",
        'A menu destination needs exactly one target menu.',
    )
    _digit_unique = models.Constraint('UNIQUE(menu_id, digit)', 'Digits are unique in a menu.')
    _digit_valid = models.Constraint("CHECK(digit ~ '^[0-9]$' AND destination_type != 'hangup')", 'A digit must lead to an internal destination.')

    @api.constrains('target_menu_id', 'menu_id')
    def _check_target_snapshot(self):
        for option in self:
            if option.target_menu_id and option.target_menu_id.snapshot_id != option.menu_id.snapshot_id:
                invalid(self.env._('Menu destinations must reference a menu in this configuration.'))


class LiwanOSTelephonyIvrBinding(models.Model):
    _name = 'liwan.telephony.ivr.binding'
    _inherit = 'liwan.telephony.ivr.mutation'
    _description = 'IVR inbound number binding'
    _liwan_scope = 'company'
    _check_company_auto = True
    _order = 'id'

    snapshot_id = fields.Many2one('liwan.telephony.ivr.snapshot', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='snapshot_id.company_id', store=True, index=True)
    number_id = fields.Many2one('liwan.telephony.line.number', required=True, ondelete='restrict', check_company=True)
    menu_key = fields.Char(required=True)
    _number_unique = models.Constraint('UNIQUE(snapshot_id, number_id)', 'A number has one menu per configuration.')
