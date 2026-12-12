# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Employee routing is an overlay: it never writes desired queue status."""
import logging
import time

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.modules.registry import Registry

from .agent_client import AGENT_BAD_ANSWER
from .feature_registry import QUEUES_FEATURE
from .telephony_ivr import lock_ivr_reference
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.protected_write import is_marked_write, marked

_logger = logging.getLogger(__name__)
MARKER = 'liwan_telephony.personal_routing'
POLICY_FIELDS = frozenset({
    'routing_dnd', 'routing_ring_seconds', 'routing_dnd_extension_id', 'routing_dnd_queue_id',
    'routing_no_answer_extension_id', 'routing_no_answer_queue_id',
})
ROUTING_FIELDS = POLICY_FIELDS | {'routing_revision', 'routing_pending'}
WRITE_KEYS = frozenset({'doNotDisturb', 'ringSeconds', 'dndDestination', 'noAnswerDestination'})
DEFAULTS = {
    'routing_dnd': False, 'routing_ring_seconds': 20, 'routing_dnd_extension_id': False,
    'routing_dnd_queue_id': False, 'routing_no_answer_extension_id': False, 'routing_no_answer_queue_id': False,
}


def invalid(field, message):
    raise ApiError(422, 'invalid', message, field=field)


def guard_personal_reference(records, kind):
    """Referenced targets must stay active and in the exact company/number that was approved."""
    records.env['liwan.telephony.routing.fence']._liwan_acquire(records.company_id)
    for field in ('routing_dnd', 'routing_no_answer'):
        if records.env['liwan.telephony.extension'].with_context(active_test=False).search_count([
            (f'{field}_{kind}_id', 'in', records.ids),
        ]):
            invalid('destination', records.env._('Employee routing uses this destination. Change it first.'))


class LiwanOSTelephonyPersonalRouting(models.Model):
    _inherit = 'liwan.telephony.extension'

    routing_dnd = fields.Boolean(default=False, copy=False)
    routing_ring_seconds = fields.Integer(default=20, required=True, copy=False)
    routing_dnd_extension_id = fields.Many2one('liwan.telephony.extension', ondelete='restrict', copy=False)
    routing_dnd_queue_id = fields.Many2one('liwan.telephony.queue', ondelete='restrict', copy=False)
    routing_no_answer_extension_id = fields.Many2one('liwan.telephony.extension', ondelete='restrict', copy=False)
    routing_no_answer_queue_id = fields.Many2one('liwan.telephony.queue', ondelete='restrict', copy=False)
    # PostgreSQL Integer is int32. The wire's monotonic microseconds fit JavaScript safe integers.
    routing_revision = fields.Char(default='0', required=True, copy=False)
    routing_pending = fields.Boolean(default=False, index=True, copy=False)

    _routing_timeout = models.Constraint('CHECK(routing_ring_seconds BETWEEN 5 AND 60)', 'Routing timeout must be 5 to 60 seconds.')
    _routing_dnd_target = models.Constraint(
        'CHECK(routing_dnd_extension_id IS NULL OR routing_dnd_queue_id IS NULL)', 'Choose one DND destination.',
    )
    _routing_no_answer_target = models.Constraint(
        'CHECK(routing_no_answer_extension_id IS NULL OR routing_no_answer_queue_id IS NULL)', 'Choose one no-answer destination.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        if (any(ROUTING_FIELDS.intersection(vals) for vals in vals_list)
                or any(f'default_{field}' in self.env.context for field in ROUTING_FIELDS)):
            raise AccessError(self.env._('Use your call routing settings to change routing.'))
        return super().create(vals_list)

    def write(self, vals):
        self._liwan_check_write_authority(vals)
        if ROUTING_FIELDS.intersection(vals) and not is_marked_write(self, MARKER, ROUTING_FIELDS, vals):
            raise AccessError(self.env._('Use your call routing settings to change routing.'))
        lifecycle = {'user_id', 'active', 'company_id', 'number'}.intersection(vals)
        changed = self.filtered(lambda row: any(
            (row[field].id or False) != (vals[field] or False) if field.endswith('_id')
            else row[field] != vals[field] for field in lifecycle
        ))
        if changed:
            self.env['liwan.telephony.routing.fence']._liwan_acquire(self.company_id)
            if vals.get('active') is False or any(
                    row.company_id.id != vals.get('company_id', row.company_id.id)
                    or row.number != vals.get('number', row.number) for row in changed):
                guard_personal_reference(changed, 'extension')
            # A retired number must be explicitly removed from the cell before it can be reused.
            if any(int(row.routing_revision) and (
                    row.number != vals.get('number', row.number)
                    or row.company_id.id != vals.get('company_id', row.company_id.id)) for row in changed):
                invalid('number', self.env._('Create a new extension to change a previously configured routing identity.'))
        configured = changed.filtered(lambda row: int(row.routing_revision))
        if not configured:
            return super().write(vals)
        handoffs = configured.filtered(lambda row: vals.get('active', row.active) and (
            not row.active or (row.user_id.id or False) != (vals.get('user_id', row.user_id.id) or False)
        ))
        reactivating = handoffs.filtered(lambda row: not row.active)
        # A plain ORM caller can catch a delivery error and continue its transaction. Keep the assignment and
        # routing checkpoint atomic in that case too; a new owner must never register against old cell policy.
        with self.env.cr.savepoint():
            result = super().write(vals)
            for row in configured:
                row._liwan_write_routing(DEFAULTS, after_commit=row not in handoffs)
                if row in handoffs:
                    try:
                        if row in reactivating:
                            self.env['liwan.telephony.agent']._liwan_request('PUT', f'/extensions/{row.number}', {
                                'database': self.env.cr.dbname, 'company_id': row.company_id.id, 'active': True,
                            })
                        row._liwan_sync_routing(strict=True)
                    except ApiError:
                        if row in reactivating:
                            # Keep an unconfirmed restoration disabled in the cell as well as in Odoo.
                            try:
                                self.env['liwan.telephony.agent']._liwan_request('DELETE', f'/extensions/{row.number}')
                            except ApiError as cleanup_error:
                                _logger.warning('Failed reactivation revocation pending for extension %s: %s', row.id, cleanup_error.code)
                        raise
        return result

    def _liwan_check_write_authority(self, vals):
        if is_marked_write(self, MARKER, ROUTING_FIELDS, vals):
            return None
        return super()._liwan_check_write_authority(vals)

    def unlink(self):
        self.check_access('unlink')
        guard_personal_reference(self, 'extension')
        numbers = self.mapped('number')
        result = super().unlink()
        agent = self.env['liwan.telephony.agent']
        if agent._liwan_is_configured():
            for number in numbers:
                agent._liwan_request('DELETE', f'/extensions/{number}')
        return result

    def _liwan_write_routing(self, values, *, after_commit=True):
        self.ensure_one()
        self.lock_for_update(allow_referencing=True)
        self.invalidate_recordset()
        revision = str(max(time.time_ns() // 1000, int(self.routing_revision) + 1))
        with marked(self.env, {MARKER: self.ids}):
            self.write({**values, 'routing_revision': revision, 'routing_pending': True})
        if after_commit:
            self._liwan_queue_routing_sync()

    def _liwan_set_routing(self, payload):
        self.ensure_one()
        if (not self.active or self.company_id != self.env.company or self.user_id != self.env.user
                or not self.env['liwan.access.service']._liwan_has_capability(
                    self.env.user, 'telephony.use', company=self.company_id)):
            raise ApiError(403, 'forbidden', self.env._('You may change only your own active extension routing.'))
        if set(payload) != WRITE_KEYS:
            invalid(sorted(set(payload) ^ WRITE_KEYS)[0], self.env._('Send all routing settings and no other fields.'))
        if type(payload['doNotDisturb']) is not bool:
            invalid('doNotDisturb', self.env._('doNotDisturb must be a boolean.'))
        if type(payload['ringSeconds']) is not int or not 5 <= payload['ringSeconds'] <= 60:
            invalid('ringSeconds', self.env._('ringSeconds must be between 5 and 60.'))
        # Shared company fence serializes destination lifecycle and cycle checks across employees.
        self.env['liwan.telephony.routing.fence']._liwan_acquire(self.company_id)
        lock_ivr_reference(self)
        self.invalidate_recordset()
        if not self.active or self.company_id != self.env.company or self.user_id != self.env.user:
            raise ApiError(403, 'forbidden', self.env._('You may change only your own active extension routing.'))
        values = {'routing_dnd': payload['doNotDisturb'], 'routing_ring_seconds': payload['ringSeconds']}
        for wire, column in (('dndDestination', 'routing_dnd'), ('noAnswerDestination', 'routing_no_answer')):
            value = payload[wire]
            extension, queue = False, False
            if value is not None:
                if (not isinstance(value, dict) or set(value) != {'type', 'id'}
                        or value.get('type') not in ('extension', 'queue')
                        or type(value.get('id')) is not int or value['id'] <= 0):
                    invalid(wire, self.env._('Choose an internal extension or queue.'))
                kind = value['type']
                if kind == 'queue':
                    self.env['liwan.entitlement.service'].require(QUEUES_FEATURE)
                    target = self.env['liwan.telephony.queue'].search([
                        ('id', '=', value['id']), ('active', '=', True), ('company_id', '=', self.company_id.id),
                    ], limit=1)
                    queue = target.id
                else:
                    target = self.search([
                        ('id', '=', value['id']), ('id', '!=', self.id), ('active', '=', True),
                        ('company_id', '=', self.company_id.id),
                    ], limit=1)
                    extension = target.id
                if not target:
                    invalid(wire, self.env._('Choose an active destination from your company.'))
            values[f'{column}_extension_id'] = extension
            values[f'{column}_queue_id'] = queue
        self._liwan_check_personal_cycles(overrides={self.id: values})
        if any(self[field].id != value if field.endswith('_id') else self[field] != value for field, value in values.items()):
            self._liwan_write_routing(values)
        elif self.routing_pending:
            self._liwan_queue_routing_sync()

    @api.model
    def _liwan_check_personal_cycles(self, *, overrides=None):
        graph = {}
        for row in self.search([('company_id', '=', self.env.company.id)]):
            values = (overrides or {}).get(row.id, {})
            edges = []
            for prefix in ('routing_dnd', 'routing_no_answer'):
                for kind in ('extension', 'queue'):
                    field = f'{prefix}_{kind}_id'
                    target = values.get(field, row[field].id)
                    if target:
                        edges.append((kind, target))
            graph['extension', row.id] = edges
        for queue in self.env['liwan.telephony.queue'].search([('company_id', '=', self.env.company.id)]):
            target = queue.no_answer_extension_id or queue.no_answer_queue_id
            graph['queue', queue.id] = [(queue.no_answer_type, target.id)] if target else []
        visiting, visited = set(), set()

        def visit(node):
            if node in visiting:
                invalid('destination', self.env._('Internal forwarding destinations cannot form a cycle.'))
            if node in visited:
                return
            visiting.add(node)
            for target in graph.get(node, []):
                visit(target)
            visiting.remove(node)
            visited.add(node)
        for node in graph:
            visit(node)

    def _liwan_routing_destination(self, prefix, *, wire=False):
        self.ensure_one()
        extension, queue = self[f'{prefix}_extension_id'], self[f'{prefix}_queue_id']
        if extension and extension.active and extension.company_id == self.company_id:
            return {'type': 'extension', 'target' if wire else 'id': extension.number if wire else extension.id}
        if (queue and queue.active and queue.company_id == self.company_id
                and self.env['liwan.entitlement.service']._liwan_feature_included(QUEUES_FEATURE)):
            return {'type': 'queue', 'target' if wire else 'id': str(queue.id) if wire else queue.id}
        return None

    def _liwan_queue_routing_sync(self):
        self.ensure_one()
        database, uid, record_id = self.env.cr.dbname, self.env.uid, self.id
        context = {**self.env.context, 'allowed_company_ids': [self.company_id.id]}

        def sync():
            try:
                with Registry(database).cursor() as cursor:
                    env = api.Environment(cursor, uid, context)
                    row = env['liwan.telephony.extension'].with_context(active_test=False).browse(record_id).exists()
                    if row:
                        row._liwan_sync_routing()
                    cursor.commit()
            except Exception as error:  # noqa: BLE001 - durable pending revision is retried by the scheduled reconciliation
                _logger.warning('Employee routing remains pending in database %s: %s', database, type(error).__name__)
        self.env.cr.postcommit.add(sync)

    def _liwan_sync_routing(self, *, strict=False, retry_stale=True):
        self.ensure_one()
        self.lock_for_update(allow_referencing=True)
        self.invalidate_recordset()
        if not int(self.routing_revision) or not self.active:
            return None
        if ((self.routing_dnd_queue_id or self.routing_no_answer_queue_id)
                and not self.env['liwan.entitlement.service']._liwan_feature_included(QUEUES_FEATURE)):
            self._liwan_write_routing({'routing_dnd_queue_id': False, 'routing_no_answer_queue_id': False})
        if not self.routing_pending:
            with marked(self.env, {MARKER: self.ids}):
                self.write({'routing_pending': True})
        body = {
            'database': self.env.cr.dbname, 'company_id': self.company_id.id, 'revision': int(self.routing_revision),
            'do_not_disturb': bool(self.routing_dnd), 'ring_seconds': self.routing_ring_seconds,
            'dnd_destination': self._liwan_routing_destination('routing_dnd', wire=True),
            'no_answer_destination': self._liwan_routing_destination('routing_no_answer', wire=True),
        }
        try:
            answer = self.env['liwan.telephony.agent']._liwan_request('PUT', f'/extensions/{self.number}/routing', body)
        except ApiError as error:
            if strict:
                raise
            if retry_stale and getattr(error.__cause__, 'code', None) == 409:
                # A reset may have reached the cell before its acknowledgement or the surrounding handoff failed.
                # The database then kept its prior policy/revision. Reassert that locked authoritative policy with
                # a fresh revision once; ordinary transport failures still retry the same pending revision.
                self._liwan_write_routing({}, after_commit=False)
                return self._liwan_sync_routing(retry_stale=False)
            _logger.warning('Employee routing remains pending for extension %s: %s', self.id, error.code)
            return None
        if (set(answer) != {'synced', 'revision'} or answer['synced'] is not True
                or type(answer['revision']) is not int or answer['revision'] != body['revision']):
            if strict:
                raise ApiError(502, 'bad_gateway', AGENT_BAD_ANSWER)
            _logger.warning('Employee routing acknowledgement mismatch for extension %s', self.id)
            return None
        with marked(self.env, {MARKER: self.ids}):
            self.write({'routing_pending': False})
        return None
