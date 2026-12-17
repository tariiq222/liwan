# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor withholding (T2): carry retained payment and invoice replay bodies to the new shapes, then provision.

``POST /api/v1/finance/payments``, ``/payments/standalone``, ``/payments/transfer``, ``/cheques`` and
``/cheques/deposits`` replay the stored response of a successful request. The payment shape, which a cheque extends and
a deposit embeds in its ``cheques``, gained ``withholding_lines`` and ``net_amount``. A payment answered before the
upgrade withheld nothing through LiwanOS, so its missing keys are ``[]`` and its own ``amount``; a payment that carries
stock withholding lines now cannot be described from its stored body and fails the upgrade instead of being guessed.
No other idempotent route answers with a payment or a cheque.
``POST /api/v1/finance/invoices`` and ``/invoices/{id}/credit-note`` and ``/debit-note`` replay an invoice detail, each
tax of whose lines gained ``withholding``: the kind read from that tax itself (``vendor_withholding.tax_kind``), as the
detail now answers it; a tax that no longer exists fails the upgrade.
Only the bodies that changed are saved; key, hash, status and dates stay. Then every company gets its finance settings
row (``vendor_withholding`` defaults to ``suggest``) and its chart's deducted withholding taxes their numbering sequence.
Idempotent.
"""
import json
import re

from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_finance.models.vendor_withholding import tax_kind

DEPOSIT_PATH = '/api/v1/finance/cheques/deposits'
PAYMENT_PATHS = (
    '/api/v1/finance/payments', '/api/v1/finance/payments/standalone', '/api/v1/finance/payments/transfer',
    '/api/v1/finance/cheques', DEPOSIT_PATH,
)
SUCCESS_STATUSES = (200, 201)
INVOICE_PATH = re.compile(r'^/api/v1/finance/invoices(/\d+/(credit|debit)-note)?$')


def _fail(row, problem):
    message = 'liwan_finance idempotency row %s (key %r): %s' % (row.id, row.key, problem)
    raise ValueError(message)


def _payment_objects(row, body):
    if not isinstance(body, dict):
        _fail(row, 'the stored payment reply is not an object')
    if row.path.endswith('/transfer'):
        legs = [body.get('outbound'), body.get('inbound')]
    elif row.path == DEPOSIT_PATH:
        legs = body.get('cheques')
        if not isinstance(legs, list):
            _fail(row, 'the stored deposit reply has no cheques')
    else:
        legs = [body]
    for leg in legs:
        if not isinstance(leg, dict) or not isinstance(leg.get('id'), int) or not isinstance(leg.get('amount'), (int, float)):
            _fail(row, 'the stored payment reply has no payment id and amount')
    return legs


def _decode(row, kind):
    try:
        return json.loads(row.body) if row.body else None
    except (TypeError, ValueError):
        _fail(row, 'the stored %s reply cannot be decoded' % kind)


def _upgrade_invoice_body(env, row):
    body = _decode(row, 'invoice')
    if not isinstance(body, dict) or not isinstance(body.get('lines'), list):
        _fail(row, 'the stored invoice reply has no lines')
    changed = False
    for line in body['lines']:
        for tax in line.get('taxes') or ():
            if 'withholding' in tax:
                continue
            record = env['account.tax'].browse(tax.get('id')).exists() if isinstance(tax.get('id'), int) else None
            if not record:
                _fail(row, 'tax %r of the stored invoice reply no longer exists' % tax.get('id'))
            tax['withholding'] = tax_kind(record)
            changed = True
    if changed:
        row.write({'body': json.dumps(body)})
    return changed


def _upgrade_body(env, row):
    body = _decode(row, 'payment')
    changed = False
    for payment in _payment_objects(row, body):
        if 'withholding_lines' in payment and 'net_amount' in payment:
            continue
        record = env['account.payment'].browse(payment['id']).exists()
        if record and record.withholding_line_ids:
            _fail(row, 'payment %s carries withholding lines its stored reply cannot describe' % payment['id'])
        payment.setdefault('withholding_lines', [])
        payment.setdefault('net_amount', payment['amount'])
        changed = True
    if changed:
        row.write({'body': json.dumps(body)})
    return changed


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    rows = env['liwan.finance.idempotency'].search([('method', '=', 'POST'), ('path', 'in', PAYMENT_PATHS)], order='id')
    for row in rows.filtered(lambda item: item.status in SUCCESS_STATUSES):
        _upgrade_body(env, row)
    invoices = env['liwan.finance.idempotency'].search([('method', '=', 'POST'), ('path', '=like', '/api/v1/finance/invoices%')], order='id')
    for row in invoices.filtered(lambda item: item.status in SUCCESS_STATUSES and INVOICE_PATH.match(item.path)):
        _upgrade_invoice_body(env, row)
    env['liwan.finance.settings']._liwan_provision_all()
