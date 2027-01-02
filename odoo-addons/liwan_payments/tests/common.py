# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import os
from datetime import timedelta
from unittest.mock import patch

from odoo import Command
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_core.models.secret_box import KEY_ID_ENV, KEYS_ENV

PAYMOB_CREDENTIALS = {
    'paymob_public_key': 'egy_pk_test_spike',
    'paymob_secret_key': 'egy_sk_test_never_returned',
    'paymob_hmac_key': 'hmac_never_returned',
    'paymob_api_key': 'api_never_returned',
}

# The two values of stock's ``res.company.account_price_include``. Every test states the one its expected figures are
# computed under: stock's own default is ``tax_excluded`` and ``liwan_api_account`` makes a new root start
# ``tax_included``, so relying on either default makes a figure pass in one installation and fail in the other.
TAX_EXCLUDED = 'tax_excluded'
TAX_INCLUDED = 'tax_included'

# The capabilities of applications this addon does not depend on, with the stock group each one gives its holder. A
# standalone install has none of them, so ``role`` creates the ones it is asked for.
APPLICATION_CAPABILITIES = {
    'finance.invoices.read': 'account.group_account_readonly',
    'sales.read': 'sales_team.group_sale_salesman',
}


def company_values(name, price_mode=TAX_EXCLUDED, **values):
    """Values for a company that states the price mode its expected figures are computed under.

    A branch states its root's own value: base copies the root-delegated field on ``create`` and
    ``_check_root_delegated_fields`` refuses a branch that differs.
    """
    return {'name': name, 'account_price_include': price_mode, **values}


def branch_values(name, root, **values):
    """Values for a branch of ``root`` that states the root's own price mode, as base's delegation requires."""
    return company_values(name, price_mode=root.account_price_include, parent_id=root.id, **values)


class LiwanPaymentsCase(LiwanApiCase):
    """The shared liwan_api fixture plus a system administrator and the company's stock Paymob provider."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Every figure below is computed under ``tax_included``: 115 with a 15% tax is 100 + 15, never 115 + 17.25.
        # Stating it here, before the fixture posts any journal item (stock refuses the change afterwards), keeps
        # those figures independent of the installation's default: stock's own is ``tax_excluded`` and
        # ``liwan_api_account`` makes a new root start ``tax_included``.
        cls.env.company.write({'account_price_include': TAX_INCLUDED})
        if not os.environ.get(KEYS_ENV):  # a class that also derives from an inbox case already has its key
            key = base64.urlsafe_b64encode(os.urandom(32)).decode()
            env_patch = patch.dict(os.environ, {KEYS_ENV: f'k1:{key}', KEY_ID_ENV: 'k1'})
            env_patch.start()
            cls.addClassCleanup(env_patch.stop)
        cls.admin = new_test_user(
            cls.env, login='payments_admin', password='payments_admin_pass_123',
            name='Payments administrator', groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.admin, [{
            'role_id': cls.env.ref('liwan_core.role_system_admin').id,
            'company_id': cls.env.company.id,
        }])
        cls.paymob = cls.env['payment.provider'].search([
            ('code', '=', 'paymob'), ('company_id', '=', cls.env.company.id),
        ], limit=1)

    @classmethod
    def role(cls, key, *capabilities):
        """A role that holds exactly ``capabilities``."""
        Permission = cls.env['liwan.access.permission']
        permissions = Permission
        for capability in capabilities:
            permissions |= Permission.search([('key', '=', capability)]) or Permission.create({
                'key': capability, 'name_ar': 'اختبار', 'name_en': 'Test', 'domain': capability.partition('.')[0],
                'resource': 'test', 'action': 'read', 'description_ar': 'اختبار', 'group_xmlid': APPLICATION_CAPABILITIES[capability],
            })
        return cls.env['liwan.access.role'].create({
            'key': key, 'name_ar': key, 'name_en': key, 'type': 'built_in', 'permission_ids': [Command.set(permissions.ids)],
        })

    @classmethod
    def grant(cls, user, key, *capabilities, company=None):
        """The assignment of a new role ``key`` that gives ``user`` the ``capabilities`` in ``company`` (the current one)."""
        return cls.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': cls.role(key, *capabilities).id, 'company_id': (company or cls.env.company).id,
        })

    def login_admin(self):
        self.authenticate('payments_admin', 'payments_admin_pass_123')

    def join_before_the_refusal(self):
        """Lets a customer with documents become a contact, as data written before ``customer_has_documents`` may hold it.

        ``liwan_customers`` refuses it; without that addon the method does not exist and nothing does.
        """
        return patch.object(self.registry['res.partner'], '_liwan_owns_documents', lambda _partners: False, create=True)

    def set_commercial_mode(self, mode):
        """Fixture-only conversion of the tenant between the two commercial modes (the ORM refuses it in production)."""
        source = {'saas': 'control_plane', 'non_saas': 'local_policy'}[mode]
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, valid_until=NULL WHERE id=%s',
            [mode, source, self.env.ref('liwan_platform.tenant_profile').id],
        )
        self.env.invalidate_all()
        self.env.registry.clear_cache()

    def set_price_mode(self, root, mode):
        """State the price mode of a whole establishment before any journal item exists (stock refuses it afterwards).

        The root and every branch, archived ones included, are written together: with ``liwan_api_account`` installed
        base's root delegation would copy the value anyway, and without it nothing does, so the helper does not depend on
        which of the two installations runs. A branch never carries a mode different from its root's.
        """
        establishment = self.env['res.company'].with_context(active_test=False).search([('id', 'child_of', root.id)])
        establishment.write({'account_price_include': mode})
        return root


class LiwanPayerCase(LiwanPaymentsCase):
    """A live Paymob gateway (fake keys, no network) and a posted 115 SAR customer invoice."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        sar = cls.env.ref('base.SAR')
        sar.active = True
        cls.paymob.sudo().write({
            **PAYMOB_CREDENTIALS,
            'paymob_account_country_id': cls.env.ref('base.sa').id,
            'state': 'enabled',
            'is_published': True,
        })
        cls._unlink_zatca_when_registered(cls.env.company)
        cls.customer = cls.env['res.partner'].create({'name': 'Payer customer', 'email': 'payer@example.test'})
        cls.invoice = cls.customer_invoice()
        cls.invoice._portal_ensure_token()
        cls.card = cls.env.ref('payment.payment_method_card')

    @classmethod
    def _unlink_zatca_when_registered(cls, company):
        """Take the ZATCA format off the journals of ``company`` when it is registered for VAT.

        Only a registered company's sale journals send ZATCA e-invoices, which refuse to post through a journal that
        is not onboarded; an unregistered one carries no such link. liwan_sales and liwan_sales_crm register the
        company in the shared database, so the fixture settles it here instead of assuming either state.
        """
        zatca = cls.env.ref('l10n_sa_edi.edi_sa_zatca', raise_if_not_found=False)
        if zatca and company.liwan_establishment_vat_registered:
            cls.env['account.journal'].search([('company_id', '=', company.id)]).edi_format_ids = [Command.unlink(zatca.id)]

    def owe_zatca(self):
        """Register the company for VAT with sales journals that send ZATCA documents and are not linked: ``liwan_finance``
        refuses its new online orders. A test that needs that rule itself is skipped in a run without the addon."""
        if 'liwan.finance.settings' not in self.env:
            self.skipTest('liwan_finance, which refuses an order that cannot be invoiced, is not installed')
        company = self.env.company
        company.write({'vat': '300000000000003', 'liwan_vat_registered': True, 'account_fiscal_country_id': self.env.ref('base.sa').id})
        self.env['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'sale')]).edi_format_ids = [
            Command.link(self.env.ref('l10n_sa_edi.edi_sa_zatca').id),
        ]

    def zatca_linked(self):
        """A context in which every journal is linked to ZATCA."""
        return patch.object(self.registry['account.journal'], '_liwan_zatca_linked', lambda _journal: True)

    @classmethod
    def customer_invoice(cls, amount=115.0, move_type='out_invoice', post=True):
        invoice = cls.env['account.move'].create({
            'move_type': move_type,
            'partner_id': cls.customer.id,
            'currency_id': cls.env.ref('base.SAR').id,
            'invoice_date': '2026-10-28',
            'invoice_date_due': '2026-11-27',
            'invoice_line_ids': [Command.create({'name': 'Service', 'quantity': 1, 'price_unit': amount, 'tax_ids': []})],
        })
        if post:
            invoice.action_post()
        return invoice

    @classmethod
    def statement_link(cls, partner=None, company=None):
        """The statement link of ``partner`` (the payer customer by default) and its token, issued as the server does."""
        service = cls.env['liwan.payments.service']
        statement = service._liwan_statement_issue(partner or cls.customer, company or cls.env.company)
        return statement, service._liwan_statement_path(statement).rpartition('=')[2]

    def summary_url(self, invoice=None, token=None):
        invoice = invoice or self.invoice
        return f'/api/v1/public/payments/invoices/{invoice.id}?access_token={token or invoice.access_token}'

    def start_url(self, invoice=None):
        return f'/api/v1/public/payments/invoices/{(invoice or self.invoice).id}/transactions'

    @classmethod
    def paymob_transaction(cls, amount, **link):
        """A Paymob checkout of ``amount`` SAR for the document named by ``link`` (``invoice_ids`` or ``sale_order_ids``)."""
        Transaction = cls.env['payment.transaction']
        return Transaction.create({
            'provider_id': cls.paymob.id,
            'payment_method_id': cls.card.id,
            'reference': Transaction._compute_reference('paymob', **link),
            'amount': amount,
            'currency_id': cls.env.ref('base.SAR').id,
            'partner_id': cls.customer.id,
            'operation': 'online_redirect',
            'provider_reference': '987654',
            **link,
        })

    @staticmethod
    def paymob_notification(tx, amount_cents, success=True, **flags):
        """A Paymob notification after the stock controller's normalization."""
        return {
            'merchant_order_id': tx.reference, 'order': '987654', 'amount_cents': str(amount_cents),
            'currency': 'SAR', 'success': 'true' if success else 'false', 'pending': 'false',
            'is_auth': 'false', 'is_capture': 'false', 'is_standalone_payment': 'true',
            'is_voided': 'false', 'is_refunded': 'false',
            'data.message': 'Approved' if success else 'Declined',
            **flags,
        }

    def age(self, transactions, delta=timedelta(), **parts):
        """Move the creation and the last state change of ``transactions`` back in time.

        ``create_date`` is a log-access field, so ``write`` drops it silently; one statement shifts it together
        with the last state change, so a checkout never looks newer than its own last change. ``delta`` is a
        ``timedelta`` and the keyword arguments are its ``timedelta`` parts.
        """
        shift = delta + timedelta(**parts)
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE payment_transaction SET create_date = create_date - %s, last_state_change = last_state_change - %s'
            ' WHERE id IN %s',
            [shift, shift, tuple(transactions.ids)],
        )
        self.env.invalidate_all()

    def expire(self):
        """Run the expiry cron; its per-order commits are no-ops inside the test transaction."""
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, processed=0, **_: float('inf'))
        self.env['sale.order']._liwan_cron_expire_unpaid()


class LiwanOrderCase(LiwanPayerCase):
    """The payer fixture plus a service sold at 115 SAR to the customer through online orders."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['product.product'].create({
            'name': 'Consultation', 'type': 'service', 'list_price': 115.0, 'taxes_id': [Command.clear()],
        })
        cls.customer.property_product_pricelist = cls.env['product.pricelist'].create({
            'name': 'SAR', 'currency_id': cls.env.ref('base.SAR').id,
            'item_ids': [Command.create({
                'applied_on': '0_product_variant', 'product_id': cls.service.id,
                'compute_price': 'fixed', 'fixed_price': 115.0,
            })],
        })

    @classmethod
    def online_order(cls, prepayment_percent=1.0, company=None, quantity=1, product=None):
        service = cls.env['liwan.payments.service']
        order = service._liwan_new_order(company or cls.env.company, cls.customer, prepayment_percent)
        service._liwan_add_line(order, product or cls.service, quantity=quantity)
        return cls.env['sale.order'].browse(order.id)

    def pay(self, order, amount):
        """A Paymob payment of ``amount`` SAR for ``order``, notified and post-processed as the relay does."""
        tx = self.paymob_transaction(amount, sale_order_ids=[Command.set(order.ids)])
        tx._process('paymob', self.paymob_notification(tx, round(amount * 100)))
        tx._post_process()
        return tx

    def order_url(self, order, suffix=''):
        return f'/api/v1/public/payments/orders/{order.id}{suffix}'
