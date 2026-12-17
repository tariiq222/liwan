# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor withholding (T2): carry retained payment replay bodies to the new payment shape, then provision.

``POST /api/v1/finance/payments``, ``/payments/standalone`` and ``/payments/transfer`` replay the stored response of a
successful request. The payment shape gained ``withholding_lines`` and ``net_amount``. A payment answered before the
upgrade withheld nothing through LiwanOS, so its missing keys are ``[]`` and its own ``amount``; a payment that carries
stock withholding lines now cannot be described from its stored body and fails the upgrade instead of being guessed.
Only the bodies that changed are saved; key, hash, status and dates stay. Then every company gets its finance settings
row (``vendor_withholding`` defaults to ``suggest``) and its chart's deducted withholding taxes their numbering sequence.
Idempotent.
"""
import json

from odoo import SUPERUSER_ID, api

PAYMENT_PATHS = ('/api/v1/finance/payments', '/api/v1/finance/payments/standalone', '/api/v1/finance/payments/transfer')
SUCCESS_STATUSES = (200, 201)


def _fail(row, problem):
    message = 'liwan_finance idempotency row %s (key %r): %s' % (row.id, row.key, problem)
    raise ValueError(message)


def _payment_objects(row, body):
    if not isinstance(body, dict):
        _fail(row, 'the stored payment reply is not an object')
    if row.path.endswith('/transfer'):
        legs = [body.get('outbound'), body.get('inbound')]
    else:
        legs = [body]
    for leg in legs:
        if not isinstance(leg, dict) or not isinstance(leg.get('id'), int) or not isinstance(leg.get('amount'), (int, float)):
            _fail(row, 'the stored payment reply has no payment id and amount')
    return legs


def _upgrade_body(env, row):
    try:
        body = json.loads(row.body) if row.body else None
    except (TypeError, ValueError):
        _fail(row, 'the stored payment reply cannot be decoded')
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
    env['liwan.finance.settings']._liwan_provision_all()
