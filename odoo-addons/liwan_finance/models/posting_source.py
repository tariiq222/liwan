# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Stage and resume a document owned by a business source, without owning its workflow."""
import hashlib
import json
from dataclasses import dataclass

from odoo import Command
from odoo.exceptions import AccessError

from . import approval_control as control
from .posting_gate import (
    PostingRefused,
    attempt,
    is_period_locked,
    period_locked,
    require_balanced,
)
from odoo.addons.liwan_core.models.protected_write import marked

SOURCE = 'liwan.finance.source'


@dataclass(frozen=True)
class SourceAdapter:
    relation: str
    origin_field: str
    origin: str
    permission: str
    features: tuple

    def __call__(self, env, company):
        service = env['liwan.entitlement.service'].with_company(company)
        return (all(service._liwan_feature_write(key) for key in self.features)
                and env['liwan.access.service']._liwan_has_capability(env.user, self.permission, company=company))

    def domain(self, source, payment):
        return [(self.relation, '=', source.id), ('company_id', '=', source.company_id.id),
                *([] if payment else [(self.origin_field, '=', self.origin)])]


def _adapters(model):
    return (kind for kind in model.env['account.move']._liwan_posting_kinds().values()
            if isinstance(kind.adapter, SourceAdapter) and kind.adapter.relation in model._fields)


def source_kind(doc):
    for kind in _adapters(doc):
        adapter = kind.adapter
        if doc._name == 'account.move' and doc[adapter.origin_field] == adapter.origin:
            return kind
        if doc._name == 'account.payment' and kind.family == 'payments' and doc[adapter.relation]:
            return kind
    return None


def source_managed(doc):
    return bool(source_kind(doc))


def _fields(model):
    return {name for kind in _adapters(model) for name in (kind.adapter.relation, kind.adapter.origin_field, 'liwan_source_digest')
            if name in model._fields}


def _authorized(doc):
    return (doc._name, doc.id) in doc.env.cr.precommit.data.get(SOURCE, ())


def guard_source_create(model, vals_list):
    fields = _fields(model)
    if any(model.env.context.get('default_' + key) for key in fields):
        raise AccessError(model.env._('A source document cannot be supplied as a default.'))
    if any(any(vals.get(key) for key in fields) for vals in vals_list) and not _authorized(model.browse()):
        raise AccessError(model.env._('Only the originating application can create this document.'))


def guard_source_edit(docs, vals=None):
    for doc in docs:
        # CE initializes the tax country during move validation and the outstanding account during payment creation.
        computed = {'outstanding_account_id'} if doc._name == 'account.payment' else {'tax_country_id', 'is_manually_modified'}
        if _authorized(doc) or (_authorized(doc.browse()) and vals and set(vals) <= computed):
            continue
        if vals and _fields(doc).intersection(vals):
            raise AccessError(doc.env._('The document origin cannot be changed.'))
        if source_managed(doc) and (doc.state == 'draft' or not vals or 'state' in vals):
            raise PostingRefused(doc.env._('Change this document in the originating application.'), 'invalid_state')


def guard_source_post(doc):
    if source_managed(doc) and not _authorized(doc):
        raise PostingRefused(doc.env._('Post this document in the originating application.'), 'invalid_state')


def lock_source(source):
    source.ensure_one()
    control.lock_policies(source.company_id)
    control.lock(source)


def _target(source, name):
    kind = source.env['account.move']._liwan_posting_kinds()[name]
    payment = kind.family == 'payments'
    model = source.env['account.payment' if payment else 'account.move'].with_company(source.company_id)
    return model, kind.adapter, payment


def draft_ref(source, name, key):
    model, adapter, payment = _target(source, name)
    if not model.has_access('read'):
        return {}
    draft = model.search([*adapter.domain(source, payment), ('state', '=', 'draft')], limit=1)
    return {key: draft.id} if draft else {}


def stage_or_post(source, name, journal, day, values, *, lines=None, facts=None):
    """Caller holds the policy and source locks. Bind the source's normalized inputs, not its display name.

    A changed source never mutates a frozen document. Only an unbound draft can be discarded;
    the new author owns a replacement and has to start its review from scratch.
    """
    model, adapter, payment = _target(source, name)
    company = source.company_id
    env = model.env
    if journal.company_id != company or (not env.su and not adapter(env, company)):
        raise AccessError(env._('The source is not available in this company.'))
    if is_period_locked(day, journal, company=company):
        raise period_locked(field='date')
    payload = {**values, 'journal_id': journal.id, 'company_id': company.id, 'date': day, adapter.relation: source.id}
    if not payment:
        require_balanced(lines, company=company)
        payload.update({adapter.origin_field: adapter.origin, 'line_ids': list(map(Command.create, lines))})
    digest = hashlib.sha256(json.dumps([payload, facts], default=str, sort_keys=True).encode()).hexdigest()
    docs = model.search(adapter.domain(source, payment))
    if len(docs) > 1 or (docs and docs.state != 'draft'):
        raise PostingRefused(env._('The source has already been booked.'), 'duplicate')
    if docs:
        control.lock_documents(docs)
        if docs.liwan_source_digest != digest:
            if docs.liwan_approval_request_id:
                raise PostingRefused(env._('Release the previous approval before rebuilding.'), 'approval_stale')
            with marked(env, {SOURCE: [(model._name, docs.id)]}):
                docs.unlink()
            docs = model
    new = not docs
    if new:
        with marked(env, {SOURCE: [(model._name, False)]}):
            docs = model.create({**payload, 'liwan_source_digest': digest})
    if control.required(docs) and not docs.liwan_approval_request_id:
        env['liwan.operation.request']._liwan_submit_finance(docs, docs.liwan_control_revision)
        return docs
    if new and (control.segregation(docs) != 'off' or (payment and
                env['liwan.finance.settings']._liwan_choice('payment_posting_mode', company) == 'draft_then_post')):
        return docs
    with marked(env, {SOURCE: [(model._name, docs.id)]}):
        attempt(docs.action_post, day=day, journal=journal, company=company)
    if payment and docs.move_id:
        with marked(env, {SOURCE: [('account.move', docs.move_id.id)]}):
            docs.move_id.write({adapter.origin_field: adapter.origin, adapter.relation: source.id})
    return docs
