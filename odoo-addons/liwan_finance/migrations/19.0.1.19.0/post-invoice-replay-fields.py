# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Add the fiscal-position and purchase-nature keys to retained invoice replay bodies.

``POST /api/v1/finance/invoices`` and the credit/debit note routes replay the stored response of a
successful request. Their response gained ``fiscal_position`` on the invoice detail and
``purchase_nature`` on every line; both are nullable. A row stored before the upgrade lacks the
new keys and would fail the strict response shape on replay, so fill the missing keys with
``null`` and save only the bodies that changed. Every other key, value, date, status and request
hash stays untouched. A matching row whose body cannot be decoded as an invoice detail fails the
upgrade instead of being guessed.
"""
import json
import re

from odoo import SUPERUSER_ID, api

INVOICE_CREATE_PATH = '/api/v1/finance/invoices'
INVOICE_NOTE_PATH = re.compile(r'^/api/v1/finance/invoices/\d+/(?:credit|debit)-note$')
SUCCESS_STATUSES = (200, 201)


def _matches(method, path):
    return method == 'POST' and (path == INVOICE_CREATE_PATH or bool(INVOICE_NOTE_PATH.fullmatch(path or '')))


def _upgrade_body(row):
    try:
        body = json.loads(row.body) if row.body else None
    except (TypeError, ValueError) as error:
        raise ValueError(
            'liwan_finance idempotency row %s (key %r) holds an undecodable invoice replay body' % (row.id, row.key),
        ) from error
    if not isinstance(body, dict) or not isinstance(body.get('lines'), list):
        raise TypeError(
            'liwan_finance idempotency row %s (key %r) is not an invoice detail body' % (row.id, row.key),
        )
    changed = False
    if 'fiscal_position' not in body:
        body['fiscal_position'] = None
        changed = True
    for index, line in enumerate(body['lines']):
        if not isinstance(line, dict):
            raise TypeError(
                'liwan_finance idempotency row %s (key %r) has a malformed invoice line at index %s'
                % (row.id, row.key, index),
            )
        if 'purchase_nature' not in line:
            line['purchase_nature'] = None
            changed = True
    if changed:
        row.write({'body': json.dumps(body)})
    return changed


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    rows = env['liwan.finance.idempotency'].search([('method', '=', 'POST')], order='id')
    for row in rows:
        if not _matches(row.method, row.path) or row.status not in SUCCESS_STATUSES:
            continue
        _upgrade_body(row)
