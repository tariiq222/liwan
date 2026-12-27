# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
from unittest.mock import patch

from odoo import Command

from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_finance.models.invoice_paid_event import EVENT_TYPE

SENDER = 'no-reply@liwanos.example'
PUBLIC_ADDRESS = '93.184.216.34'
BACKFILL = '19.0.1.26.0/post-invoice-paid-announced.py'
UNMARK = '19.0.1.27.0/post-unmark-cheque-pending-invoices.py'
ENDPOINT_URL = 'https://hooks.example.com/in'
CUSTOMER_REF = 'CUST-0318'
ANNOUNCEMENT = 'liwan.finance.paid.announcement'
PULL = '/api/v1/integration/finance/paid-invoices'
PULL_SCOPE = 'finance.paid_invoices.read'
EPOCH = '2000-01-01T00:00:00Z'


class PaidEventMixin:
    """Subscribed endpoints, invoices of coded products, the stored ``finance.invoice.paid`` events, the announcements they
    are built from and the pull that serves them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        key = base64.urlsafe_b64encode(os.urandom(32)).decode()
        key_patch = patch.dict(os.environ, {secret_box.KEYS_ENV: f'k1:{key}', secret_box.KEY_ID_ENV: 'k1'})
        key_patch.start()
        cls.addClassCleanup(key_patch.stop)
        cls.env['ir.config_parameter'].set_param('mail.default.from', SENDER)
        cls.customer = cls.env['res.partner'].create({
            'name': 'Event Customer', 'ref': CUSTOMER_REF, 'email': 'customer@example.com', 'liwan_party': True,
        })
        cls.crm = cls.env['product.product'].create({'name': 'CRM', 'default_code': 'APP-CRM', 'type': 'service'})
        cls.credit = cls.env['product.product'].create({'name': 'AI credit', 'default_code': 'AI-CREDIT-100', 'type': 'service'})
        cls.codeless = cls.env['product.product'].create({'name': 'No code', 'type': 'service'})

    def setUp(self):
        super().setUp()
        # The endpoint URL is checked against DNS: it resolves to a public address, nothing leaves the test.
        self.patch(
            type(self.env['liwan.integration.webhook']), '_liwan_resolve',
            lambda model, host, port: [ipaddress.ip_address(PUBLIC_ADDRESS)],
        )
        self.endpoints = {company: self.subscribe(company) for company in (self.company, self.other_company)}

    def subscribe(self, company):
        """An active endpoint of ``company`` that receives the event, so events are really stored."""
        endpoint, _secret = self.env['liwan.integration.endpoint'].with_company(company)._liwan_create_endpoint({
            'name': 'Receiver', 'url': ENDPOINT_URL, 'event_types': [EVENT_TYPE],
        })
        return endpoint

    def line(self, product=None, quantity=1, **values):
        return Command.create({
            'name': product.name if product else 'Free text', 'product_id': product.id if product else False,
            'quantity': quantity, 'price_unit': 100, 'tax_ids': [], **values,
        })

    def make_move(self, move_type='out_invoice', lines=None, company=None, partner=None, post=True, **values):
        company = company or self.company
        move = self.env['account.move'].with_company(company).create({
            'move_type': move_type, 'partner_id': (partner or self.customer).id, 'invoice_date': '2026-10-18',
            'invoice_date_due': '2026-10-18', 'invoice_line_ids': lines or [self.line(self.crm, 2)], **values,
        })
        if post:
            move.action_post()
        return move

    def settle(self, move, amount=None):
        """Register a payment of ``amount`` (the whole residual by default) on ``move``."""
        company = move.company_id
        self.env['account.payment.register'].with_company(company).with_context(
            active_model='account.move', active_ids=move.ids,
        ).create({
            'amount': move.amount_residual if amount is None else amount, 'payment_date': '2026-11-01',
            'journal_id': (self.bank if company == self.company else self._journal(company, 'bank')).id,
        }).action_create_payments()

    def events(self, company=None):
        return self.env['liwan.integration.event'].sudo().search([
            ('event_type', '=', EVENT_TYPE), ('company_id', '=', (company or self.company).id),
        ], order='id')

    def data_of(self, event):
        return json.loads(event.body)['data']

    def only_event(self, company=None):
        event = self.events(company)
        self.assertEqual(len(event), 1, event.mapped('body'))
        return event

    def quantities(self):
        return [(entry['product_code'], entry['quantity']) for entry in self.data_of(self.only_event())['lines']]

    def credit_note(self, move, lines=None, *, post=True):
        """A credit note of ``move``: the whole invoice, or the given ``lines`` instead of its own."""
        note = move._reverse_moves([{'invoice_date': '2026-10-19', 'date': '2026-10-19'}])
        if lines is not None:
            note.write({'invoice_line_ids': [Command.clear(), *lines]})
        if post:
            note.action_post()
        return note

    def settle_together(self, moves):
        """One payment of all ``moves``, so they are announced at the same instant."""
        self.env['account.payment.register'].with_company(moves.company_id).with_context(
            active_model='account.move', active_ids=moves.ids,
        ).create({
            'payment_date': '2026-11-01', 'journal_id': self._journal(moves.company_id, 'bank').id, 'group_payment': True,
        }).action_create_payments()

    def announcements(self, moves):
        return self.env[ANNOUNCEMENT].search([('move_id', 'in', moves.ids)], order='id')

    def unannounce(self, moves):
        """Take back the announcement of ``moves`` with its claim, as if they had never been announced."""
        self.announcements(moves).unlink()
        moves.write({'liwan_paid_announced_at': False})

    def pull_key(self, company=None, scopes=(PULL_SCOPE,)):
        """``(key, value)`` of a secret key of ``company`` holding ``scopes``."""
        return self.env['liwan.integration.key'].with_company(company or self.company)._liwan_create_key({
            'name': 'Billing bridge', 'kind': 'secret', 'scopes': list(scopes),
        })

    def pull(self, value, **query):
        headers = {'Authorization': f'Bearer {value}'} if value else {}
        text = '&'.join(f'{name}={item}' for name, item in {'updated_since': EPOCH, **query}.items())
        return self.url_open(f'{PULL}?{text}', headers=headers)

    def pull_page(self, value, **query):
        response = self.pull(value, **query)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def walk(self, value, limit):
        """``(items, totals)`` of every page from the epoch on, each continued from the last row of the one before."""
        items, totals, since, after = [], [], EPOCH, 0
        for _page in range(50):
            page = self.pull_page(value, updated_since=since, after_id=after, limit=limit)
            items += page['items']
            totals.append(page['total'])
            if len(page['items']) < limit:
                break
            since, after = items[-1]['announced_at'], items[-1]['data']['invoice_id']
        else:
            self.fail('the pull does not end')
        return items, totals

    def run_migration(self, script, version='19.0.1.25.0'):
        path = Path(__file__).parents[1] / 'migrations' / script
        spec = importlib.util.spec_from_file_location(path.stem.replace('-', '_'), path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.env.flush_all()
        module.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def run_backfill(self, version='19.0.1.25.0'):
        """The upgrade's two scripts of the announcement mark, in version order."""
        for script in (BACKFILL, UNMARK):
            self.run_migration(script, version)
