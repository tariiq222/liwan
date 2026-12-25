# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""CL1 Sales-Finance bridge: SO confirm warn/block, sales-only isolation, boundaries, batch, auto paths and exempt_paid."""
import json
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from .common import ORDERS, SalesFinanceCase
from .test_gateway_billing import GatewayBillingCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_finance.models import credit_limit as f_cl
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method
from odoo.addons.liwan_payments.models.order_service import OrderHeld
from odoo.addons.liwan_payments.tests.receipt_common import (
    LOGGER,
    RECEIPT_LOGGER,
    ReceiptMoves,
)
from odoo.addons.liwan_sales.models.sale_order import ConfirmationHeld
from odoo.addons.liwan_sales_finance.models import credit_limit as sf_cl

FINANCE_SETTINGS = '/api/v1/finance/settings'


def _set_company_credit_mode(env, company, mode, default_limit=None):
    row = env['liwan.finance.settings'].sudo()._liwan_ensure(company)
    company.sudo().write({'account_use_credit_limit': mode != 'off'})
    env['liwan.finance.settings'].sudo().browse(row.id).write({'credit_limit_block': mode == 'block'})
    if default_limit is not None:
        env['ir.default'].sudo().set('res.partner', 'credit_limit', float(default_limit), company_id=company.id)
    env.invalidate_all()
    return row


@tagged('post_install', '-at_install', 'liwan')
class TestSalesCreditLimit(SalesFinanceCase):

    def _new_customer(self, name, *, credit_limit=None, company=None):
        partner = self.party(name)
        if credit_limit is not None:
            partner.with_company(company or self.fin).write({'credit_limit': credit_limit})
        return partner

    def _quote(self, user, partner, price=100.0, *, company=None, qty=1.0, product=None, currency_pricelist=None):
        company = company or self.fin
        prod = product or self.free_item
        vals = {'partner_id': partner.id}
        if currency_pricelist:
            vals['pricelist_id'] = currency_pricelist.id
        return self.make_order(user, company, lines=[self.line(prod, qty, price=price)], **vals)

    def test_sales_only_user_denied_credit_fields_but_enforced_without_leakage(self):
        # Verify sales-only user cannot read CE group-protected partner credit fields directly.
        seller_partner = self.customer.with_user(self.seller).with_company(self.fin)
        for field_name in ('credit', 'credit_to_invoice', 'credit_limit', 'use_partner_credit_limit'):
            with self.subTest(field=field_name), self.assertRaises(AccessError):
                seller_partner.read([field_name])

        cust = self._new_customer('NoLeak Customer', credit_limit=100.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)

        # Over-limit order (100.01 > 100.0) is blocked with safe fixed error and zero leakage.
        order = self._quote(self.seller, cust, price=100.01)
        res = self.api_as(self.seller, 'POST', f'{ORDERS}/{order.id}/confirm', json={})
        self.assertEqual(res.status_code, 422, res.text)
        body = res.json()
        self.assertEqual(body['code'], 'credit_limit_exceeded')
        self.assertNotIn('field', body)
        self.assertNotIn('details', body)
        for secret in ('100', '100.01', cust.name, 'SAR'):
            self.assertNotIn(secret, body['message'])
        order.invalidate_recordset()
        self.assertEqual(order.state, 'draft')

        # Switch to warn: same order confirms and returns action-only warnings, never on GET.
        _set_company_credit_mode(self.env, self.fin, 'warn')
        res_warn = self.api_as(self.seller, 'POST', f'{ORDERS}/{order.id}/confirm', json={})
        self.assertEqual(res_warn.status_code, 200, res_warn.text)
        self.assertEqual(res_warn.json()['state'], 'confirmed')
        self.assertEqual(res_warn.json()['warnings'], ['credit_limit_exceeded'])
        detail = self.api_as(self.seller, 'GET', f'{ORDERS}/{order.id}').json()
        self.assertNotIn('warnings', detail)

    def test_equality_zero_preexisting_ar_unbilled_so_cancel_and_child_contact(self):
        cust = self._new_customer('Boundary Customer', credit_limit=200.0)
        child = self.env['res.partner'].create({'name': 'Boundary Child', 'parent_id': cust.id, 'liwan_party': True})
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)

        # Exact equality (200 == 200) is allowed.
        eq_order = self._quote(self.seller, child, price=200.0)
        res_eq = self.api_as(self.seller, 'POST', f'{ORDERS}/{eq_order.id}/confirm', json={})
        self.assertEqual(res_eq.status_code, 200, res_eq.text)
        self.assertEqual(res_eq.json()['warnings'], [])

        # Second order (+0.01) sees unbilled 200.0 from eq_order -> blocked!
        tiny = self._quote(self.seller, cust, price=0.01)
        self.assertEqual(self.api_as(self.seller, 'POST', f'{ORDERS}/{tiny.id}/confirm', json={}).status_code, 422)

        # Cancelling eq_order removes unbilled exposure -> tiny now confirms!
        eq_order._action_cancel()
        res_tiny = self.api_as(self.seller, 'POST', f'{ORDERS}/{tiny.id}/confirm', json={})
        self.assertEqual(res_tiny.status_code, 200, res_tiny.text)

        # Zero ceiling means no ceiling, not cash-only.
        cust.with_company(self.fin).write({'credit_limit': 0.0})
        big = self._quote(self.seller, cust, price=50000.0)
        self.assertEqual(self.api_as(self.seller, 'POST', f'{ORDERS}/{big.id}/confirm', json={}).status_code, 200)

    def test_cross_branch_asymmetry_and_foreign_currency_missing_rate(self):
        cust = self._new_customer('Branch Asymmetry Customer', credit_limit=50.0, company=self.fin)
        cust.with_company(self.fin_branch).write({'credit_limit': 50.0})

        # Parent BLOCK, Branch OFF -> branch confirm allowed.
        _set_company_credit_mode(self.env, self.fin, 'block')
        _set_company_credit_mode(self.env, self.fin_branch, 'off')
        br_order = self._quote(self.branch_biller, cust, price=100.0, company=self.fin_branch)
        self.assertEqual(self.api_as(self.branch_biller, 'POST', f'{ORDERS}/{br_order.id}/confirm', json={}).status_code, 200)

        # Inverse: Parent OFF, Branch BLOCK -> branch confirm blocked even when parent is off.
        _set_company_credit_mode(self.env, self.fin, 'off')
        _set_company_credit_mode(self.env, self.fin_branch, 'block')
        br_order2 = self._quote(self.branch_biller, cust, price=100.0, company=self.fin_branch)
        self.assertEqual(self.api_as(self.branch_biller, 'POST', f'{ORDERS}/{br_order2.id}/confirm', json={}).status_code, 422)

        # Missing FX rate in block mode returns generic 422 missing_exchange_rate (not credit_limit_exceeded).
        _set_company_credit_mode(self.env, self.fin, 'block')
        eur = self.env.ref('base.EUR')
        eur.write({'active': True})
        self.env['res.currency.rate'].search([('currency_id', '=', eur.id)]).unlink()
        eur_pl = self.env['product.pricelist'].create({'name': 'EUR PL', 'currency_id': eur.id, 'company_id': self.fin.id})
        fx_order = self._quote(self.seller, cust, price=10.0, currency_pricelist=eur_pl)
        fx_res = self.api_as(self.seller, 'POST', f'{ORDERS}/{fx_order.id}/confirm', json={})
        self.assertEqual(fx_res.status_code, 422, fx_res.text)
        self.assertEqual(fx_res.json()['code'], 'missing_exchange_rate')

    def test_batch_confirm_atomic_rollback_and_direct_orm_bypass_refused(self):
        cust = self._new_customer('Batch Customer', credit_limit=100.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        o1 = self._quote(self.seller, cust, price=60.0)
        o2 = self._quote(self.seller, cust, price=60.0)

        # Confirming both together: o1 fits (60 <= 100), o2 exceeds (120 > 100) -> BOTH roll back, no mail sent.
        with patch.object(type(o1), '_send_order_confirmation_mail') as mail_spy:
            with self.assertRaises(ConfirmationHeld):
                (o1 | o2).with_context(send_email=True).action_confirm()
        mail_spy.assert_not_called()
        (o1 | o2).invalidate_recordset()
        self.assertEqual((o1.state, o2.state), ('draft', 'draft'))

        # Direct ORM write and create (including default_state) entering 'sale' are refused in block mode.
        with self.assertRaises(ConfirmationHeld):
            o1.write({'state': 'sale'})
        with self.assertRaises(ConfirmationHeld):
            self.env['sale.order'].with_company(self.fin).create({
                'partner_id': cust.id, 'company_id': self.fin.id, 'state': 'sale',
            })
        with self.assertRaises(ConfirmationHeld):
            self.env['sale.order'].with_company(self.fin).with_context(default_state='sale').create({
                'partner_id': cust.id, 'company_id': self.fin.id,
            })

    def test_create_default_company_and_access_checks_before_blocking(self):
        cust = self._new_customer('Access Guard Customer', credit_limit=100.0, company=self.fin)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        _set_company_credit_mode(self.env, self.fin_branch, 'off', default_limit=0.0)

        # default_company_id pointing to a blocking company cannot bypass block mode from an off-mode working company.
        with self.assertRaises(ConfirmationHeld):
            self.env['sale.order'].with_company(self.fin_branch).with_context(default_company_id=self.fin.id).create({
                'partner_id': cust.id, 'state': 'sale',
            })
        with self.assertRaises(ConfirmationHeld):
            self.env['sale.order'].with_company(self.fin_branch).with_context(
                default_company_id=self.fin.id, default_state='sale',
            ).create({'partner_id': cust.id})

        # Multi-company seller with sales role in both parent and branch.
        multi_seller = self.member('cl1_multi_seller', self.fin, 'liwan_sales.role_sales_agent')
        multi_seller.write({'company_ids': [Command.link(self.fin_branch.id)]})
        self.env['liwan.access.assignment'].create({
            'user_id': multi_seller.id,
            'role_id': self.env.ref('liwan_sales.role_sales_agent').id,
            'company_id': self.fin_branch.id,
        })
        multi_branch_order = self._quote(multi_seller, cust, price=60.0, company=self.fin_branch)

        # Branch-only seller who holds membership-only (no sales grant) in blocking parent fin.
        branch_only_seller = self.member('cl1_branch_only_seller', self.fin_branch, 'liwan_sales.role_sales_agent')
        branch_only_seller.write({'company_ids': [Command.link(self.fin.id)]})
        own_branch_order = self._quote(branch_only_seller, cust, price=60.0, company=self.fin_branch)
        self.assertTrue(own_branch_order.with_user(branch_only_seller).with_company(self.fin_branch).has_access('write'))

        fin_order = self._quote(self.seller, cust, price=60.0, company=self.fin)
        branch_order = self._quote(self.branch_biller, cust, price=60.0, company=self.fin_branch)

        # Unauthorized caller (no sale.order create/write ACL), foreign-company caller, unscoped cross-company
        # caller, and membership-only caller without sales grant in target company all get AccessError,
        # never ConfirmationHeld (422), and elevated is_credit_limit_blocking is not even invoked.
        denied_calls = (
            ('outsider_create', lambda: self.env['sale.order'].with_user(self.outsider).with_company(self.fin).create({
                'partner_id': cust.id, 'company_id': self.fin.id, 'state': 'sale',
            })),
            ('outsider_write', lambda: fin_order.with_user(self.outsider).write({'state': 'sale'})),
            ('accountant_create', lambda: self.env['sale.order'].with_user(self.accountant).with_company(self.fin).create({
                'partner_id': cust.id, 'company_id': self.fin.id, 'state': 'sale',
            })),
            ('foreign_create_explicit', lambda: self.env['sale.order'].with_user(self.branch_biller).create({
                'partner_id': cust.id, 'company_id': self.fin.id, 'state': 'sale',
            })),
            ('foreign_create_default_ctx', lambda: self.env['sale.order'].with_user(self.branch_biller).with_context(
                default_company_id=self.fin.id,
            ).create({'partner_id': cust.id, 'state': 'sale'})),
            ('foreign_write_order', lambda: fin_order.with_user(self.branch_biller).write({'state': 'sale'})),
            ('foreign_write_recompany', lambda: branch_order.with_user(self.branch_biller).write({
                'state': 'sale', 'company_id': self.fin.id,
            })),
            ('membership_only_create_in_fin', lambda: self.env['sale.order'].with_user(branch_only_seller).with_company(self.fin).create({
                'partner_id': cust.id, 'company_id': self.fin.id, 'state': 'sale',
            })),
            ('membership_only_create_default_ctx', lambda: self.env['sale.order'].with_user(branch_only_seller).with_company(
                self.fin_branch,
            ).with_context(
                allowed_company_ids=[self.fin_branch.id, self.fin.id],
                default_company_id=self.fin.id,
            ).create({'partner_id': cust.id, 'state': 'sale'})),
            ('membership_only_write_recompany', lambda: own_branch_order.with_user(branch_only_seller).with_company(
                self.fin_branch,
            ).with_context(
                allowed_company_ids=[self.fin_branch.id, self.fin.id],
            ).write({'state': 'sale', 'company_id': self.fin.id})),
            ('unscoped_multi_seller_create', lambda: self.env['sale.order'].with_user(multi_seller).with_company(
                self.fin_branch,
            ).with_context(
                allowed_company_ids=[self.fin_branch.id, self.fin.id],
                default_company_id=self.fin.id,
            ).create({'partner_id': cust.id, 'state': 'sale'})),
            ('unscoped_multi_seller_write_recompany', lambda: multi_branch_order.with_user(multi_seller).with_company(
                self.fin_branch,
            ).with_context(
                allowed_company_ids=[self.fin_branch.id, self.fin.id],
            ).write({'state': 'sale', 'company_id': self.fin.id})),
        )
        with patch.object(sf_cl, 'is_credit_limit_blocking', wraps=sf_cl.is_credit_limit_blocking) as blocking_spy:
            for label, action in denied_calls:
                with self.subTest(case=label):
                    with self.assertRaises(AccessError) as ctx:
                        action()
                    self.assertNotIsInstance(ctx.exception, ConfirmationHeld)
        blocking_spy.assert_not_called()

        # Authorized non-su default_company_id callers (parent-scoped liwan_capability_scope and base.group_system)
        # still hit ConfirmationHeld when targeting a blocking branch from an off-mode parent company.
        _set_company_credit_mode(self.env, self.fin, 'off', default_limit=0.0)
        _set_company_credit_mode(self.env, self.fin_branch, 'block', default_limit=0.0)
        parent_scope = ((('sales.read',), 'all'),)
        multi_fin_order = self._quote(multi_seller, cust, price=60.0, company=self.fin)

        with self.assertRaises(ConfirmationHeld):
            self.env['sale.order'].with_user(multi_seller).with_company(self.fin).with_context(
                allowed_company_ids=[self.fin.id, self.fin_branch.id],
                liwan_capability_scope=parent_scope,
                default_company_id=self.fin_branch.id,
            ).create({'partner_id': cust.id, 'state': 'sale'})
        with self.assertRaises(ConfirmationHeld):
            self.env['sale.order'].with_user(multi_seller).with_company(self.fin).with_context(
                allowed_company_ids=[self.fin.id, self.fin_branch.id],
                liwan_capability_scope=parent_scope,
                default_company_id=self.fin_branch.id,
                default_state='sale',
            ).create({'partner_id': cust.id})
        with self.assertRaises(ConfirmationHeld):
            multi_fin_order.with_user(multi_seller).with_company(self.fin).with_context(
                allowed_company_ids=[self.fin.id, self.fin_branch.id],
                liwan_capability_scope=parent_scope,
            ).write({'state': 'sale', 'company_id': self.fin_branch.id})

        sys_seller = new_test_user(
            self.env, login='cl1_sys_seller', password='x', name='CL1 Sys Seller',
            groups='base.group_system,sales_team.group_sale_salesman',
            company_id=self.fin.id,
            company_ids=[Command.set((self.fin | self.fin_branch).ids)],
        )
        sys_fin_order = self._quote(sys_seller, cust, price=60.0, company=self.fin)
        with self.assertRaises(ConfirmationHeld):
            self.env['sale.order'].with_user(sys_seller).with_company(self.fin).with_context(
                allowed_company_ids=[self.fin.id, self.fin_branch.id],
                default_company_id=self.fin_branch.id,
            ).create({'partner_id': cust.id, 'state': 'sale'})
        with self.assertRaises(ConfirmationHeld):
            sys_fin_order.with_user(sys_seller).with_company(self.fin).with_context(
                allowed_company_ids=[self.fin.id, self.fin_branch.id],
            ).write({'state': 'sale', 'company_id': self.fin_branch.id})

    def _paid_by_open_cheque(self, partner, amount):
        """A posted invoice of ``amount`` that a received (not yet collected) cheque settles: the receivable is back to zero."""
        self.env['liwan.finance.settings'].sudo()._liwan_ensure(self.fin).write({'module_cheques': True})
        journal = self.env['account.journal'].with_company(self.fin)._liwan_setup_cheque_journal()
        invoice = self.env['account.move'].with_company(self.fin).create({
            'move_type': 'out_invoice', 'partner_id': partner.id, 'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({'name': 'Owed', 'quantity': 1, 'price_unit': amount, 'tax_ids': [Command.clear()]})],
        })
        invoice.action_post()
        cheque = self.env['account.payment'].with_company(self.fin).create({
            'liwan_is_cheque': True, 'liwan_cheque_number': 'SF-1', 'liwan_cheque_bank_name': 'Drawer Bank', 'amount': amount,
            'date': '2026-10-19', 'journal_id': journal.id, 'partner_id': partner.id, 'payment_type': 'inbound',
            'partner_type': 'customer', 'payment_method_line_id': cheque_method(journal, 'inbound').id,
        })
        cheque.action_post()
        lines = (invoice.line_ids | cheque.move_id.line_ids).filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        lines.reconcile()
        self.assertEqual(partner.with_company(self.fin).credit, 0.0)
        self.assertEqual(cheque._liwan_cheque_status(), 'in_hand')
        return cheque

    def test_open_cheque_keeps_the_order_in_exposure_in_block_and_warn_until_ignored(self):
        cust = self._new_customer('Cheque Exposure Customer', credit_limit=100.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self._paid_by_open_cheque(cust, 100.0)
        # The invoice is settled, yet 100 is owed until the bank pays the cheque: a new order of 100 exceeds the limit.
        order = self._quote(self.seller, cust, price=100.0)
        held = self.api_as(self.seller, 'POST', f'{ORDERS}/{order.id}/confirm', json={})
        self.assertEqual((held.status_code, held.json()['code']), (422, 'credit_limit_exceeded'), held.text)
        order.invalidate_recordset()
        self.assertEqual(order.state, 'draft')
        # Warn mode confirms with the action-only warning.
        _set_company_credit_mode(self.env, self.fin, 'warn')
        warned = self.api_as(self.seller, 'POST', f'{ORDERS}/{order.id}/confirm', json={})
        self.assertEqual((warned.status_code, warned.json()['warnings']), (200, ['credit_limit_exceeded']), warned.text)
        # Ignoring open cheques restores the stock exposure: an order of the same size passes in block mode.
        _set_company_credit_mode(self.env, self.fin, 'block')
        self.env['liwan.finance.settings'].sudo()._liwan_ensure(self.fin).write({'credit_open_cheques': 'ignore'})
        self.env.invalidate_all()
        cust2 = self._new_customer('Cheque Ignored Customer', credit_limit=100.0)
        self._paid_by_open_cheque(cust2, 100.0)
        free = self._quote(self.seller, cust2, price=100.0)
        self.assertEqual(self.api_as(self.seller, 'POST', f'{ORDERS}/{free.id}/confirm', json={}).status_code, 200)

    def test_block_admission_touches_fence_without_bumping_revision(self):
        cust = self._new_customer('Fence Customer', credit_limit=500.0)
        row = _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        before_rev, before_fence = row.revision, row.approval_fence
        order = self._quote(self.seller, cust, price=100.0)
        res = self.api_as(self.seller, 'POST', f'{ORDERS}/{order.id}/confirm', json={})
        self.assertEqual(res.status_code, 200, res.text)
        row.invalidate_recordset()
        self.assertEqual(row.revision, before_rev)
        self.assertEqual(row.approval_fence, before_fence + 1)

    def test_entitlement_off_leaves_bridge_inactive(self):
        cust = self._new_customer('NoEnt Customer', credit_limit=10.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        order = self._quote(self.seller, cust, price=100.0)
        # Turn finance.enabled off (retained-read does NOT activate bridge enforcement).
        set_probe_feature(self, 'finance.enabled', False)
        try:
            res = self.api_as(self.seller, 'POST', f'{ORDERS}/{order.id}/confirm', json={})
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.json()['warnings'], [])
        finally:
            set_probe_feature(self, 'finance.enabled', True)

    def test_customer_acceptance_auto_confirm_held_preserves_answer_without_leak(self):
        cust = self._new_customer('Accept Customer', credit_limit=50.0)
        cust.email = 'accept_cl1@example.test'
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.set_answer('accept', True)
        order = self._quote(self.seller, cust, price=100.0)
        sent = self.send_via_api(self.seller, order.id)
        self.assertEqual(sent['state'], 'sent')
        token = order._portal_ensure_token()

        res = self.api('POST', f'/api/v1/public/sales/quotations/{order.id}/accept', json={'access_token': token})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body['answer'], 'accepted')
        self.assertEqual(body['state'], 'sent')
        self.assertNotIn('warnings', body)
        self.assertNotIn('credit', json.dumps(body).lower())
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sent')
        self.assertEqual(order.liwan_answer, 'accepted')


@tagged('post_install', '-at_install', 'liwan')
class TestExemptPaidCreditLimit(ReceiptMoves, GatewayBillingCase):

    def _online_order(self, partner, price=115.0, prepayment_percent=1.0, company=None):
        company = company or self.fin
        service = self.env['liwan.payments.service']
        order = service._liwan_new_order(company, partner, prepayment_percent)
        service._liwan_add_line(order, self.free_item.product_variant_id, quantity=1)
        order.order_line.write({'price_unit': price})
        return self.env['sale.order'].browse(order.id)

    def _done_tx(self, order, amount, *, ref='987654', operation='online_redirect', state='done', partner=None, currency=None, company=None, extra_orders=None):
        Transaction = self.env['payment.transaction']
        orders = order | extra_orders if extra_orders else order
        tx = Transaction.create({
            'provider_id': self.paymob.id,
            'payment_method_id': self.card.id,
            'reference': Transaction._compute_reference('paymob', sale_order_ids=[Command.set(orders.ids)]),
            'amount': amount,
            'currency_id': (currency or order.currency_id).id,
            'partner_id': (partner or order.partner_id).id,
            'company_id': (company or order.company_id).id,
            'operation': operation,
            'provider_reference': ref,
            'sale_order_ids': [Command.set(orders.ids)],
        })
        if state == 'done':
            tx._set_done()
        elif state == 'authorized':
            self.env.flush_all()
            self.env.cr.execute("UPDATE payment_transaction SET state = 'authorized' WHERE id = %s", [tx.id])
            tx.invalidate_recordset()
        elif state == 'pending':
            tx._set_pending()
        elif state == 'error':
            tx._set_error('failed')
        return tx

    def test_fully_paid_online_order_exempt_in_warn_and_block_with_zero_verdict_calls(self):
        partner = self.party('Exempt Paid Online')
        partner.with_company(self.fin).write({'credit_limit': 10.0})
        # Pre-existing over-limit exposure still exempts fully paid non-staff online order.
        for mode in ('warn', 'block'):
            with self.subTest(mode=mode):
                _set_company_credit_mode(self.env, self.fin, mode, default_limit=0.0)
                # Exact full payment.
                order_exact = self._online_order(partner, price=115.0)
                tx_exact = self._done_tx(order_exact, 115.0, ref=f'exact_{mode}')
                with patch.object(f_cl, 'credit_verdict', wraps=f_cl.credit_verdict) as spy:
                    tx_exact._post_process()
                spy.assert_not_called()
                self.assertEqual(order_exact.state, 'sale')

                # Overpayment.
                order_over = self._online_order(partner, price=115.0)
                tx_over = self._done_tx(order_over, 130.0, ref=f'over_{mode}')
                with patch.object(f_cl, 'credit_verdict', wraps=f_cl.credit_verdict) as spy:
                    tx_over._post_process()
                spy.assert_not_called()
                self.assertEqual(order_over.state, 'sale')

                # Split payments (two distinct captures summing to total).
                order_split = self._online_order(partner, price=115.0, prepayment_percent=0.3)
                self._done_tx(order_split, 50.0, ref=f'split1_{mode}')
                tx2 = self._done_tx(order_split, 65.0, ref=f'split2_{mode}')
                with patch.object(f_cl, 'credit_verdict', wraps=f_cl.credit_verdict) as spy:
                    tx2._post_process()
                spy.assert_not_called()
                self.assertEqual(order_split.state, 'sale')

    def test_mixed_batch_checks_non_exempt_order_while_skipping_exempt_order(self):
        partner = self.party('Mixed Batch Online')
        partner.with_company(self.fin).write({'credit_limit': 50.0})
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)

        exempt_order = self._online_order(partner, price=115.0)
        self._done_tx(exempt_order, 115.0, ref='mixed_exempt')
        unpaid_order = self._online_order(partner, price=115.0)

        with self.assertRaises(ConfirmationHeld):
            (exempt_order | unpaid_order).action_confirm()
        (exempt_order | unpaid_order).invalidate_recordset()
        self.assertEqual((exempt_order.state, unpaid_order.state), ('draft', 'draft'))

    def test_non_exempt_cases_stay_subject_to_block_mode(self):
        partner = self.party('NonExempt Online')
        partner.with_company(self.fin).write({'credit_limit': 50.0})
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)

        # 1. One currency increment short (114.99 < 115.00).
        o_short = self._online_order(partner, price=115.0)
        self._done_tx(o_short, 114.99, ref='short_01')
        with self.assertRaises(ConfirmationHeld):
            o_short.action_confirm()

        # 2. Satisfied 30% deposit (34.50 < 115.00).
        o_dep = self._online_order(partner, price=115.0, prepayment_percent=0.3)
        self._done_tx(o_dep, 34.50, ref='dep_30')
        with self.assertRaises(ConfirmationHeld):
            o_dep.action_confirm()

        # 3. Auth-only (authorized state, NOT done).
        o_auth = self._online_order(partner, price=115.0)
        self._done_tx(o_auth, 115.0, ref='auth_only', state='authorized')
        with self.assertRaises(ConfirmationHeld):
            o_auth.action_confirm()

        # 4. Pending / error / missing payment.
        o_pend = self._online_order(partner, price=115.0)
        self._done_tx(o_pend, 115.0, ref='pend_1', state='pending')
        with self.assertRaises(ConfirmationHeld):
            o_pend.action_confirm()

        # 5. Fully paid STAFF quotation is NEVER exempt!
        staff_q = self.staff_order(percent=1.0)
        tx_staff = self.start_checkout(staff_q)
        staff_q.partner_id.with_company(self.fin).write({'credit_limit': 50.0})
        self.settle(staff_q.amount_total, tx_staff.reference)
        staff_q.invalidate_recordset()
        self.assertEqual(staff_q.state, 'sent')
        self.assertEqual(tx_staff.state, 'done')
        self.assertFalse(staff_q.invoice_ids)

        # 6. Shared transaction linked to two orders.
        o_s1 = self._online_order(partner, price=115.0)
        o_s2 = self._online_order(partner, price=115.0)
        self._done_tx(o_s1, 230.0, ref='shared_tx', extra_orders=o_s2)
        with self.assertRaises(ConfirmationHeld):
            o_s1.action_confirm()

        # 7. Another payer's money for an order whose own invoice is on another customer: it is recorded there.
        other_partner = self.party('Other Payer')
        o_wp = self._online_order(partner, price=115.0)
        tx_wp = self._done_tx(o_wp, 115.0, ref='wrong_partner', partner=other_partner)
        invoice = self.env['account.move'].with_company(self.fin).create({
            'move_type': 'out_invoice', 'partner_id': other_partner.id, 'currency_id': o_wp.currency_id.id,
            'invoice_line_ids': [Command.create({
                'name': 'Ordered', 'quantity': 1, 'price_unit': 115.0, 'tax_ids': [],
                'sale_line_ids': [Command.set(o_wp.order_line.ids)],
            })],
        })
        tx_wp.invoice_ids = invoice
        self.assertEqual((o_wp.invoice_ids, tx_wp._liwan_payment_customer()), (invoice, other_partner))
        with self.assertRaises(ConfirmationHeld):
            o_wp.action_confirm()

        # 8. Duplicate gateway identity across two transactions.
        o_dup = self._online_order(partner, price=115.0)
        self._done_tx(o_dup, 60.0, ref='dup_ref')
        self._done_tx(o_dup, 60.0, ref='dup_ref')
        with self.assertRaises(ConfirmationHeld):
            o_dup.action_confirm()

        # 9. Capture/void child tree rejected for exemption.
        o_child = self._online_order(partner, price=115.0)
        parent_tx = self._done_tx(o_child, 115.0, ref='tree_parent')
        self.env['payment.transaction'].create({
            'provider_id': self.paymob.id, 'payment_method_id': self.card.id,
            'reference': f'{parent_tx.reference}-cap', 'amount': 115.0,
            'currency_id': o_child.currency_id.id, 'partner_id': partner.id,
            'company_id': self.fin.id, 'operation': 'online_direct',
            'source_transaction_id': parent_tx.id, 'state': 'done',
        })
        with self.assertRaises(ConfirmationHeld):
            o_child.action_confirm()

        # 10. Pre-confirm refund dropping net below total -> blocked; refund leaving net >= total -> exempt.
        o_ref_short = self._online_order(partner, price=115.0)
        tx_rs = self._done_tx(o_ref_short, 115.0, ref='ref_short')
        self.env['payment.transaction'].create({
            'provider_id': self.paymob.id, 'payment_method_id': self.card.id,
            'reference': f'{tx_rs.reference}-ref', 'amount': -1.0,
            'currency_id': o_ref_short.currency_id.id, 'partner_id': partner.id,
            'company_id': self.fin.id, 'operation': 'refund',
            'source_transaction_id': tx_rs.id, 'state': 'done',
        })
        with self.assertRaises(ConfirmationHeld):
            o_ref_short.action_confirm()

        o_ref_ok = self._online_order(partner, price=115.0)
        tx_rok = self._done_tx(o_ref_ok, 130.0, ref='ref_ok')
        self.env['payment.transaction'].create({
            'provider_id': self.paymob.id, 'payment_method_id': self.card.id,
            'reference': f'{tx_rok.reference}-ref', 'amount': -15.0,
            'currency_id': o_ref_ok.currency_id.id, 'partner_id': partner.id,
            'company_id': self.fin.id, 'operation': 'refund',
            'source_transaction_id': tx_rok.id, 'state': 'done',
        })
        o_ref_ok.action_confirm()
        self.assertEqual(o_ref_ok.state, 'sale')

        # 11. Non-su caller does not get exempt_paid.
        o_nonsu = self._online_order(partner, price=115.0)
        self._done_tx(o_nonsu, 115.0, ref='nonsu_ref')
        self.assertFalse(o_nonsu.with_user(self.boss)._liwan_exempt_paid())

        # 12. Post-confirm refund does not undo confirmation.
        self.env['payment.transaction'].create({
            'provider_id': self.paymob.id, 'payment_method_id': self.card.id,
            'reference': f'{tx_rok.reference}-ref2', 'amount': -100.0,
            'currency_id': o_ref_ok.currency_id.id, 'partner_id': partner.id,
            'company_id': self.fin.id, 'operation': 'refund',
            'source_transaction_id': tx_rok.id, 'state': 'done',
        })
        o_ref_ok.invalidate_recordset()
        self.assertEqual(o_ref_ok.state, 'sale')

    def _moving_contact(self, ref):
        """A customer with a credit limit of 10, the customer its contact is about to leave it for, and that contact."""
        service = self.env['liwan.customers.service']
        old = service._liwan_create({'name': f'Former {ref}', 'is_company': True})
        new = service._liwan_create({'name': f'Next {ref}', 'is_company': True})
        contact = service._liwan_create({'name': f'Contact {ref}', 'parent_id': old.id})
        old.with_company(self.fin).write({'credit_limit': 10.0})
        return old, new, contact

    def _paid_then_moved(self, ref):
        """An online order of a contact that paid 50 of 115, recorded on its customer, and then left for another one."""
        old, new, contact = self._moving_contact(ref)
        order = self._online_order(contact, price=115.0)
        first = self._done_tx(order, 50.0, ref=f'{ref}_first')
        first._post_process()
        self.assertEqual((order.state, first.payment_id.partner_id), ('draft', old))
        contact.write({'parent_id': new.id})
        self.assertEqual((order.partner_id, first.partner_id, contact.commercial_partner_id), (old, contact, new))
        return order, first, contact

    def test_a_paid_order_stays_exempt_after_its_contact_left_the_customer(self):
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        order, _first, _contact = self._paid_then_moved('moved')
        rest = self._done_tx(order, 65.0, ref='moved_rest')
        with patch.object(f_cl, 'credit_verdict', wraps=f_cl.credit_verdict) as spy:
            rest._post_process()
        spy.assert_not_called()
        self.assertEqual(order.state, 'sale')

    def test_a_payment_confirmed_after_its_contact_left_confirms_the_order_and_is_recorded(self):
        """Stock confirms the order first: held there, the captured money would be recorded nowhere."""
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        for automatic_invoice in ('False', 'True'):
            with self.subTest(automatic_invoice=automatic_invoice):
                self.env['ir.config_parameter'].sudo().set_param('sale.automatic_invoice', automatic_invoice)
                old, new, contact = self._moving_contact(f'started {automatic_invoice}')
                order = self._online_order(contact, price=115.0)
                tx = self._done_tx(order, 115.0, state='draft')
                contact.write({'parent_id': new.id})
                self.assertEqual((order.partner_id, tx.partner_id, contact.commercial_partner_id), (old, contact, new))
                tx._process('paymob', self.paymob_notification(tx, 11500))
                tx._post_process()
                payment = tx.payment_id
                self.assertEqual((order.state, bool(order.invoice_ids)), ('sale', automatic_invoice == 'True'))
                self.assertEqual((payment.amount, payment.partner_id, payment.move_id.line_ids.partner_id), (115.0, old, old))

    def test_a_confirmation_retried_after_the_payment_is_recorded_exempts_a_contact_under_a_company(self):
        """The payment is booked on the company, the order names its contact: the same customer, confirmed late."""
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        old, _new, contact = self._moving_contact('retried')
        order = self._online_order(contact, price=115.0)
        refusal = self.refuse('sale.order', '_action_confirm')
        with mute_logger(LOGGER):
            tx = self._done_tx(order, 115.0, ref='retried')
            tx._post_process()
        self.assert_recorded(tx, 115.0)
        self.assertEqual((order.state, tx.payment_id.partner_id, order.partner_id), ('draft', old, contact))
        refusal['on'] = False
        self.finish_due()
        self.assertEqual((order.state, tx.liwan_invoice_cause), ('sale', False))

    def test_the_signed_webhook_of_a_tenant_without_finance_records_confirms_and_invoices(self):
        set_probe_feature(self, 'finance.enabled', False)
        order = self._online_order(self.party('No finance'), price=115.0)
        order.partner_id.email = 'no_finance@example.test'
        tx = self.settle(115.0, self.start_checkout(order).reference)
        self.assert_recorded(tx, 115.0)
        self.assertEqual((order.state, tx.liwan_invoice_cause, order.invoice_ids.state, order.invoice_ids.amount_residual),
                         ('sale', False, 'posted', 0.0))

    # ---- a deposit from a customer above the limit (owner decision 6) ----

    def _over_limit(self, name, limit=10.0):
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        partner = self.party(name)
        partner.with_company(self.fin).write({'credit_limit': limit})
        return partner

    def _payer_status(self, order):
        return self.env['liwan.payments.payer']._liwan_status(order)

    def test_a_deposit_that_could_not_confirm_its_order_is_not_offered(self):
        partner = self._over_limit('Deposit above the limit')
        order = self._online_order(partner, prepayment_percent=0.3)
        self.assertEqual((order._liwan_pay_state(), self._payer_status(order)), ('not_payable', 'not_payable'))
        with self.assertRaises(OrderHeld):
            self.env['liwan.payments.service']._liwan_payment_path(order)
        refused = self.api('POST', f'/api/v1/public/payments/orders/{order.id}/transactions', json={
            'access_token': order._portal_ensure_token(), 'provider_id': self.paymob.id, 'payment_method_id': self.card.id,
        })
        self.assertEqual((refused.status_code, refused.json()['code']), (409, 'not_payable'))
        # Paid whole it is exempt from the limit, and within the limit or in warn mode a deposit is offered.
        self.assertEqual(self._online_order(partner)._liwan_pay_state(), 'payable')
        partner.with_company(self.fin).write({'credit_limit': 500.0})
        self.assertEqual(order._liwan_pay_state(), 'payable')
        partner.with_company(self.fin).write({'credit_limit': 10.0})
        _set_company_credit_mode(self.env, self.fin, 'warn')
        self.assertEqual(order._liwan_pay_state(), 'payable')

    def _deposit_captured_above_the_limit(self, name):
        """A deposit whose checkout started within the limit and was captured above it: recorded, its order held."""
        partner = self._over_limit(name, limit=500.0)
        order = self._online_order(partner, prepayment_percent=0.3)
        self.assertEqual(self._payer_status(order), 'payable')
        partner.with_company(self.fin).write({'credit_limit': 10.0})
        with mute_logger(LOGGER):
            tx = self._done_tx(order, 34.5, ref=name)
            tx._liwan_post_process_now()
        self.assert_recorded(tx, 34.5)
        self.assertEqual((order.state, tx.liwan_invoice_cause, self._payer_status(order)), ('draft', 'order_held', 'under_review'))
        self.assertFalse(order.invoice_ids | tx.invoice_ids)
        return partner, order, tx

    @mute_logger(LOGGER)
    def test_a_held_order_is_cancelled_at_its_deadline_and_its_deposit_is_due_back(self):
        _partner, order, tx = self._deposit_captured_above_the_limit('Held to the end')
        attempts = []
        original = type(order).action_confirm
        self.patch(type(order), 'action_confirm', lambda orders: attempts.append(orders.ids) or original(orders))
        self.expire()
        self.finish_due()
        self.assertEqual((order.state, tx.liwan_invoice_cause, attempts), ('draft', 'order_held', []))
        self.past_deadline(order)
        self.expire()
        self.assertEqual((order.state, attempts), ('cancel', [order.ids]))
        self.assertEqual((order.liwan_refund_due_amount, tx.liwan_invoice_cause), (34.5, 'order_held'))
        self.finish_due()
        self.assertEqual((order.state, tx.liwan_invoice_cause, order.invoice_ids.ids), ('cancel', 'order_held', []))
        self.env['liwan.payments.service']._liwan_record_refund(order, 34.5, 'HELD-R-1')
        self.assertEqual((order.liwan_refund_due_amount, tx.liwan_invoice_cause), (0.0, False))

    @mute_logger(LOGGER)
    def test_a_held_order_is_confirmed_and_invoiced_once_the_limit_is_raised(self):
        partner, order, tx = self._deposit_captured_above_the_limit('Raised in time')
        partner.with_company(self.fin).write({'credit_limit': 500.0})
        self.past_deadline(order)
        self.expire()
        invoice = order.invoice_ids
        self.assertEqual((order.state, tx.liwan_invoice_cause, tx.invoice_ids), ('sale', False, invoice))
        self.assertEqual((invoice.state, invoice.amount_total, invoice.amount_residual), ('posted', 34.5, 0.0))
        self.assertEqual(self._payer_status(order), 'paid')

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_deposit_of_a_staff_quotation_captured_above_the_limit_confirms_it_once_the_limit_is_raised(self):
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        order = self.staff_order(percent=0.3)
        partner = order.partner_id.with_company(self.fin)
        partner.write({'credit_limit': 5000.0})
        reference = self.start_checkout(order).reference
        partner.write({'credit_limit': 10.0})
        tx = self.settle(30.0, reference)
        order.invalidate_recordset()
        self.assert_recorded(tx, 30.0)
        self.assertEqual((order.state, tx.liwan_invoice_cause, self._payer_status(order)), ('sent', 'order_held', 'not_payable'))
        self.finish_due()
        self.assertEqual((order.state, tx.liwan_invoice_cause), ('sent', 'order_held'))
        partner.write({'credit_limit': 5000.0})
        self.finish_due()
        invoice = order.invoice_ids
        self.assertEqual((order.state, tx.liwan_invoice_cause, tx.invoice_ids), ('sale', False, invoice))
        self.assertEqual((invoice.state, invoice.amount_total, invoice.amount_residual), ('posted', 30.0, 0.0))

    def test_the_rest_paid_after_the_contact_left_exempts_before_it_is_recorded(self):
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        order, first, contact = self._paid_then_moved('late')
        rest = self._done_tx(order, 65.0, ref='late_rest', partner=contact)
        self.assertFalse(rest.payment_id)
        self.assertTrue(order._liwan_exempt_paid())
        rest._post_process()
        self.assertEqual((order.state, rest.payment_id.partner_id), ('sale', first.payment_id.partner_id))

    def test_money_not_on_the_account_of_the_customer_never_exempts(self):
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        customer, stranger = self.party('Charged customer'), self.party('Foreign payer')
        customer.with_company(self.fin).write({'credit_limit': 10.0})

        foreign = self._online_order(customer, price=115.0)
        first = self._done_tx(foreign, 50.0, ref='foreign_first', partner=stranger)
        # By itself the payment goes to the customer of the order: a caller that names the payer keeps it on the payer.
        Transaction = self.registry['payment.transaction']
        create_payment = Transaction._create_payment
        with patch.object(Transaction, '_create_payment', lambda tx: create_payment(tx, partner_id=stranger.id)):
            first._post_process()
        self.assertEqual((first.payment_id.partner_id, first.payment_id.move_id.line_ids.partner_id), (stranger, stranger))
        self._done_tx(foreign, 65.0, ref='foreign_rest')

        # Neither gets a payment any more: the first was post-processed, the second is refunded in part.
        lost, first, _contact = self._paid_then_moved('lost')
        self._done_tx(lost, 65.0, ref='lost_rest')
        self.assertTrue(lost._liwan_exempt_paid())
        first.payment_id = False

        refunded, _first, contact = self._paid_then_moved('refunded')
        rest = self._done_tx(refunded, 80.0, ref='refunded_rest', partner=contact)
        self.assertTrue(refunded._liwan_exempt_paid())
        rest._create_child_transaction(15.0, is_refund=True)._set_done()

        cancelled, first, _contact = self._paid_then_moved('cancelled')
        self._done_tx(cancelled, 65.0, ref='cancelled_rest')
        self.assertTrue(cancelled._liwan_exempt_paid())
        first.payment_id.action_cancel()

        shared, first, _contact = self._paid_then_moved('shared')
        self._done_tx(shared, 65.0, ref='shared_rest')
        self.assertTrue(shared._liwan_exempt_paid())
        first.sale_order_ids = shared | self._online_order(customer, price=115.0)

        for name, order in {'foreign': foreign, 'lost': lost, 'refunded': refunded, 'cancelled': cancelled, 'shared': shared}.items():
            with self.subTest(case=name):
                self.assertGreaterEqual(order._liwan_net_received(), order.amount_total)
                self.assertFalse(order._liwan_exempt_paid())
                with self.assertRaises(ConfirmationHeld):
                    order.action_confirm()
                self.assertIn(order.state, ('draft', 'sent'))

    def test_money_of_a_foreign_payer_recorded_on_the_customer_of_the_order_exempts(self):
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        customer = self.party('Charged customer')
        customer.with_company(self.fin).write({'credit_limit': 10.0})
        payer = self.party('Foreign payer')
        order = self._online_order(customer, price=115.0)
        first = self._done_tx(order, 50.0, ref='helped_first', partner=payer)
        first._post_process()
        self.assertEqual((order.state, first.payment_id.partner_id), ('draft', customer))
        self._done_tx(order, 65.0, ref='helped_rest', partner=payer)
        self.assertTrue(order._liwan_exempt_paid())

    def test_paymob_auth_only_notification_does_not_exempt_until_captured(self):
        partner = self.party('Paymob AuthOnly Online')
        partner.with_company(self.fin).write({'credit_limit': 50.0})
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)

        order = self._online_order(partner, price=115.0)
        tx = self._done_tx(order, 115.0, ref='987654', state='draft')
        # Real Paymob auth-only notification (success=true, is_auth=true, is_capture=false) stays pending, never done.
        tx._process('paymob', self.paymob_notification(
            tx, 11500, is_auth='true', is_capture='false', is_standalone_payment='false',
        ))
        self.assertEqual(tx.state, 'pending')
        self.assertFalse(order._liwan_exempt_paid())
        with self.assertRaises(ConfirmationHeld):
            order.action_confirm()
        self.assertEqual(order.state, 'draft')

        # Subsequent explicit capture settles tx to done and exempts the fully collected online order in block mode.
        tx._process('paymob', self.paymob_notification(
            tx, 11500, is_auth='false', is_capture='true', is_standalone_payment='false',
        ))
        self.assertEqual(tx.state, 'done')
        with patch.object(f_cl, 'credit_verdict', wraps=f_cl.credit_verdict) as spy:
            tx._post_process()
        spy.assert_not_called()
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sale')
