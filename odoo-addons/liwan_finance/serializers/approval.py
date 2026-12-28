# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_approval_service.serializers.operations import (
    dump_request_steps,
    dump_step,
    person,
)
from odoo.addons.liwan_finance.models import approval_control as control
from odoo.addons.liwan_finance.models.finance_approval_process import (
    REVIEW,
    can_read_kind,
)
from odoo.addons.liwan_finance.models.finance_approval_request import (
    can_manage,
    can_release,
    creator_blocked,
    holds,
)


def _summary(process):
    steps = [dump_step(process, step) for step in process.step_ids.sorted('sequence')]
    return {
        'id': process.id, 'name': process.name, 'revision': process.revision,
        'steps': [{k: s[k] for k in ('name', 'resolver', 'resolver_label', 'reviewers')} for s in steps],
    }


def dump_binding(env, kind):
    processes = env['liwan.operation.process']
    settings = processes._liwan_finance_settings(kind)
    own = settings.company_id == env.company
    can_manage_here = own and env['liwan.finance.settings']._liwan_can_manage()
    binding = settings.policy_ids.filtered(lambda p: p.kind == kind).process_id
    scope = processes._liwan_finance_scope(kind)
    local = scope.browse(binding._liwan_local_process(env.company).id) if binding else scope
    choices = processes._liwan_finance_processes(kind) if own else local
    return {
        'process': _summary(local) if local else None,
        'processes': [_summary(item) for item in choices],
        'href': f'/settings/apps/finance/approvals/{kind}/edit' if local and can_manage_here else None,
        'can_manage': can_manage_here,
    }


def _actions(doc, record, result):
    if doc.state != 'draft' or not doc.env['liwan.entitlement.service']._liwan_feature_write('finance.enabled'):
        return
    if doc._name == 'account.move' and doc._liwan_closed_documents():
        return
    allowed = result['allowed_actions']
    if not result['frozen']:
        if result['required'] and can_manage(doc):
            allowed.append('submit')
        return
    if record.state == 'pending' and record.requester_id != doc.env.user and holds(doc, REVIEW) and record._decidable_reviews():
        if creator_blocked(doc):
            result['blocked_actions'].append({'action': 'approve', 'reason': 'segregation_violation'})
        elif control.digest(doc) != record.finance_digest:
            result['blocked_actions'].append({'action': 'approve', 'reason': 'approval_stale'})
        else:
            allowed.append('approve')
        allowed.append('reject')
    if can_release(doc, record):
        allowed.append('withdraw')


def dump_approval(doc, detail=False):
    """Summary for target readers; participant names, comments and evidence require additional live grants."""
    doc = control.canonical(doc)
    env = doc.env
    result = {
        'required': False, 'status': 'not_required', 'frozen': False,
        'request_id': None, 'revision': None, 'document_revision': doc.liwan_control_revision,
        'allowed_actions': [], 'blocked_actions': [],
    }
    if detail:
        result.update(steps=None, events=None, cycle=None, process_revision=None)
    if not env['liwan.finance.settings']._liwan_module_enabled('approvals', doc.company_id):
        return result
    kind = doc._liwan_posting_kind()
    if not kind.policy or not can_read_kind(env, env.user, doc.company_id, kind):
        return result
    result['required'] = control.required(doc)
    bound = doc.liwan_approval_request_id
    if bound:
        record = bound._liwan_finance_scope(doc)
        result['frozen'] = doc.state == 'draft'
        result['status'] = 'approved' if record.state == 'done' else record.state
    else:
        record = env['liwan.operation.request']._liwan_finance_history(doc)
        if record:
            result['status'] = 'rejected' if record.state == 'rejected' else 'withdrawn'
        elif result['required']:
            result['status'] = 'not_submitted'
    _actions(doc, record, result)
    if not record:
        return result
    participant = record.requester_id == env.user or (env.user in record.participant_ids and holds(doc, REVIEW))
    visible = participant or holds(doc, 'finance.audit.read')
    if visible or 'withdraw' in result['allowed_actions']:
        result.update(request_id=record.id, revision=record.revision)
    if detail and visible:
        result.update(
            steps=dump_request_steps(record, include_resolver=True), cycle=record.cycle, process_revision=record.process_revision,
            events=[{
                'id': event.id, 'kind': event.kind, 'actor': person(event.actor_id), 'comment': event.comment or '',
                'cycle': event.cycle, 'created_at': iso(event.create_date),
            } for event in record.event_ids],
        )
    return result
