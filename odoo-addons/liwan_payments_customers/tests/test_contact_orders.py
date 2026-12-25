# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A contact that leaves its customer: the customer keeps its orders and quotations, with every agreed term as it was."""
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.tools import SQL

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.tests.common import LiwanOrderCase

ADDRESSES = ('partner_id', 'partner_invoice_id', 'partner_shipping_id')
# What every write changes on a row, whatever it writes.
WRITE_LOG = ('write_date', 'write_uid')
WRITER_GROUPS = 'base.group_user,liwan_customers.group_customers_party_writer'
STOCK_TABLES = ('stock_picking', 'stock_move', 'stock_move_line', 'stock_quant')


class ContactOrdersCase(LiwanOrderCase):
    """``contact`` buys for ``old`` and may leave for ``new``. The orders are agreed under one set of terms; afterwards
    ``reprice`` gives both customers and the contact others, so any derivation from a written customer shows."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parties = cls.env['liwan.customers.service']
        cls.old = cls.parties._liwan_create({'name': 'Old customer', 'is_company': True, 'email': 'old@example.test'})
        cls.new = cls.parties._liwan_create({'name': 'New customer', 'is_company': True, 'email': 'new@example.test'})
        cls.contact = cls.parties._liwan_create({'name': 'Contact', 'parent_id': cls.old.id, 'email': 'contact@example.test'})
        cls.colleague = cls.parties._liwan_create({'name': 'Colleague', 'parent_id': cls.old.id})
        cls.newcomer = cls.parties._liwan_create({'name': 'Someone of the new customer', 'parent_id': cls.new.id})
        cls.elsewhere = cls.parties._liwan_create({'name': 'Third company', 'is_company': True})
        cls.env['ir.config_parameter'].set_param('account.use_invoice_terms', True)
        cls.env.company.write({'terms_type': 'plain', 'invoice_terms': '<p>Agreed note</p>'})
        cls.agreed_pricelist = cls.customer.property_product_pricelist
        cls.set_terms('Agreed', cls.agreed_pricelist, cls.old | cls.contact)
        cls.customer = cls.contact  # whom the payments fixture sells to and charges

    @classmethod
    def set_terms(cls, label, pricelist, partners):
        """Give ``partners`` a price list, payment terms, a fiscal position, a salesperson and an analytic account of their
        own, all named after ``label``."""
        seller = new_test_user(cls.env, login=f'seller_{label}'.lower(), groups='base.group_user,sales_team.group_sale_salesman')
        cls.env['crm.team'].create({'name': label, 'member_ids': [Command.link(seller.id)]})
        partners.write({
            'property_product_pricelist': pricelist.id,
            'property_payment_term_id': cls.env['account.payment.term'].create({'name': label}).id,
            'property_account_position_id': cls.env['account.fiscal.position'].create({'name': label}).id,
            'user_id': seller.id,
        })
        plan = cls.env['account.analytic.plan'].create({'name': label})
        account = cls.env['account.analytic.account'].create({'name': label, 'plan_id': plan.id})
        cls.env['account.analytic.distribution.model'].create([
            {'partner_id': partner.id, 'analytic_distribution': {str(account.id): 100}} for partner in partners
        ])

    @classmethod
    def reprice(cls):
        """Change everything stock derives from a customer, after the orders were agreed."""
        usd = cls.env.ref('base.USD')
        usd.active = True
        cls.env['account.analytic.distribution.model'].search([]).unlink()
        for label, partners in (('Later', cls.old | cls.contact), ('Other', cls.new)):
            cls.set_terms(label, cls.env['product.pricelist'].create({'name': label, 'currency_id': usd.id}), partners)
        cls.env.company.invoice_terms = '<p>Later note</p>'
        cls.env.flush_all()

    @classmethod
    def order_of(cls, partner=None, **values):
        """A draft quotation with a discounted line, for the contact unless ``partner`` is given."""
        order = cls.env['sale.order'].create({
            'partner_id': (partner or cls.contact).id,
            'validity_date': fields.Date.add(fields.Date.today(), days=9),
            'order_line': [
                Command.create({'display_type': 'line_section', 'name': 'Section'}),
                Command.create({'product_id': cls.service.id, 'product_uom_qty': 3, 'discount': 10}),
            ],
            **values,
        })
        order._portal_ensure_token()
        return order

    def orders_in_every_state(self):
        orders = {name: self.order_of() for name in ('draft', 'sent', 'signed', 'confirmed', 'locked', 'cancelled')}
        (orders['sent'] | orders['signed']).action_quotation_sent()
        orders['signed'].write({'signed_by': 'Contact', 'signed_on': fields.Datetime.now()})
        (orders['confirmed'] | orders['locked']).action_confirm()
        orders['locked'].action_lock()
        orders['cancelled']._action_cancel()
        orders['paid'] = self.online_order()
        self.pay(orders['paid'], orders['paid'].amount_total)
        orders['paid draft'] = self.online_order(prepayment_percent=1.0)
        self.pay(orders['paid draft'], 40.0)
        self.assertEqual(
            {name: order.state for name, order in orders.items()},
            {
                'draft': 'draft', 'sent': 'sent', 'signed': 'sent', 'confirmed': 'sale', 'locked': 'sale',
                'cancelled': 'cancel', 'paid': 'sale', 'paid draft': orders['paid draft'].state,
            },
        )
        self.assertIn(orders['paid draft'].state, ('draft', 'sent'))
        return orders

    def rows(self, table, ids=None):
        """Every stored column of ``table`` as ``{id: {column: value}}``, the write log left out."""
        self.env.flush_all()
        where = SQL('WHERE t.id = ANY(%s)', list(ids)) if ids is not None else SQL()
        self.env.cr.execute(SQL('SELECT to_jsonb(t) FROM %s t %s', SQL.identifier(table), where))
        rows = [row for row, in self.env.cr.fetchall()]
        return {row['id']: {key: value for key, value in row.items() if key not in WRITE_LOG} for row in rows}

    def changes(self, before, after):
        """``{id: {column: (before, after)}}`` of two ``rows`` of the same records."""
        self.assertEqual(set(before), set(after))
        changed = {
            row_id: {key: (value, after[row_id][key]) for key, value in row.items() if after[row_id][key] != value}
            for row_id, row in before.items()
        }
        return {row_id: values for row_id, values in changed.items() if values}

    def relations(self, orders):
        """The stored many2many values of the orders and their lines."""
        self.env.invalidate_all()
        return {
            (record._name, record.id, field.name): record[field.name].ids
            for records in (orders, orders.order_line)
            for field in records._fields.values() if field.type == 'many2many' and field.store
            for record in records
        }

    def join_before_the_refusal(self):
        """Lets a customer with documents become a contact, as data written before ``customer_has_documents`` may hold it."""
        return patch.object(self.registry['res.partner'], '_liwan_owns_documents', lambda _partners: False)

    def leave(self, **values):
        self.contact.write(values or {'parent_id': self.new.id})
        self.env.flush_all()
        self.env.invalidate_all()


@tagged('post_install', '-at_install', 'liwan')
class TestContactOrders(ContactOrdersCase):

    def test_the_fixture_shows_a_derivation(self):
        """Written the plain way, the same customer change takes the later terms on a draft: the pins below matter."""
        order = self.order_of()
        self.reprice()
        before = self.rows('sale_order', order.ids)
        order.partner_id = self.old
        changed = self.changes(before, self.rows('sale_order', order.ids))[order.id]
        self.assertLessEqual(
            {'pricelist_id', 'currency_id', 'payment_term_id', 'fiscal_position_id', 'note'}, set(changed),
        )

    def test_only_the_addresses_change_in_every_state_and_way_of_leaving(self):
        orders = self.orders_in_every_state()
        self.reprice()
        records = self.env['sale.order'].union(*orders.values())
        lines = records.order_line
        moved = {field: (self.contact.id, self.old.id) for field in ADDRESSES}
        expected = {**dict.fromkeys(orders, moved), 'signed': {**moved, 'liwan_signer_id': (None, self.contact.id)}}
        for values in ({'parent_id': self.new.id}, {'parent_id': False}, {'is_company': True}):
            with self.subTest(values=values), self.env.cr.savepoint() as savepoint:
                before, lines_before = self.rows('sale_order', records.ids), self.rows('sale_order_line', lines.ids)
                relations = self.relations(records)
                self.leave(**values)
                self.assertNotEqual(self.contact.commercial_partner_id, self.old)
                changed = self.changes(before, self.rows('sale_order', records.ids))
                self.assertEqual({name: changed.get(order.id) for name, order in orders.items()}, expected)
                self.assertEqual(
                    self.changes(lines_before, self.rows('sale_order_line', lines.ids)),
                    {line.id: {'order_partner_id': (self.contact.id, self.old.id)} for line in lines},
                )
                self.assertEqual(self.relations(records), relations)
                savepoint.rollback()
                self.env.invalidate_all()

    def test_an_address_chosen_on_purpose_stays(self):
        ours = self.order_of(partner_invoice_id=self.elsewhere.id, partner_shipping_id=self.colleague.id)
        theirs = self.order_of(self.elsewhere, partner_invoice_id=self.contact.id, partner_shipping_id=self.contact.id)
        self.leave()
        self.assertEqual([ours[field] for field in ADDRESSES], [self.old, self.elsewhere, self.colleague])
        self.assertEqual([theirs[field] for field in ADDRESSES], [self.elsewhere, self.contact, self.contact])

    def test_an_order_of_the_customer_addressed_to_the_contact_follows_the_customer(self):
        by_company = self.order_of(self.old, partner_invoice_id=self.contact.id, partner_shipping_id=self.contact.id)
        by_colleague = self.order_of(self.colleague, partner_invoice_id=self.contact.id)
        shipping = by_colleague.partner_shipping_id
        self.leave()
        self.assertEqual([by_company[field] for field in ADDRESSES], [self.old] * 3)
        self.assertEqual([by_colleague[field] for field in ADDRESSES], [self.colleague, self.old, shipping])

    def test_an_order_made_after_the_move_belongs_to_the_new_customer(self):
        kept = self.order_of()
        self.leave()
        made = self.order_of()
        self.contact.write({'name': 'Renamed'})
        self.assertEqual((kept.partner_id, made.partner_id), (self.old, self.contact))
        self.leave(parent_id=False)
        self.assertEqual((kept.partner_id, made.partner_id), (self.old, self.new))

    def test_the_person_who_edits_customers_needs_no_sales_right(self):
        order = self.order_of()
        writer = new_test_user(self.env, login='contact_orders_writer', groups=WRITER_GROUPS)
        with self.assertRaises(AccessError):
            order.with_user(writer).write({'client_order_ref': 'Refused'})
        self.parties.with_user(writer)._liwan_update(self.contact.with_user(writer), {'parent_id': self.new.id})
        self.assertEqual([order[field] for field in ADDRESSES], [self.old] * 3)

    def hidden_follower(self, writer):
        """A contact under the moving contact that ``writer`` may not read."""
        follower = self.env['res.partner'].create({'name': 'Hidden follower', 'parent_id': self.contact.id, 'liwan_party': True})
        self.env['ir.rule'].create({
            'name': 'contact orders test: a hidden contact', 'model_id': self.env['ir.model']._get_id('res.partner'),
            'domain_force': f"[('id', '!=', {follower.id})]",
        })
        self.assertEqual(follower.commercial_partner_id, self.old)
        with self.assertRaises(AccessError):
            follower.with_user(writer).read(['name'])
        return follower

    def test_the_orders_of_a_follower_the_writer_cannot_read_stay_too(self):
        writer = new_test_user(self.env, login='contact_orders_blind', groups=WRITER_GROUPS)
        follower = self.hidden_follower(writer)
        order = self.order_of(follower)
        self.parties.with_user(writer)._liwan_update(self.contact.with_user(writer), {'parent_id': self.new.id})
        self.assertEqual(follower.commercial_partner_id, self.new)
        self.assertEqual([order[field] for field in ADDRESSES], [self.old] * 3)

    def test_the_hook_reads_no_field_of_a_contact_the_writer_cannot_read(self):
        writer = new_test_user(self.env, login='contact_orders_blind', groups=WRITER_GROUPS)
        follower = self.hidden_follower(writer)
        order = self.order_of(follower)
        self.env.flush_all()
        self.env.invalidate_all()
        former = {follower.with_user(writer): self.old.with_user(writer)}
        self.env['res.partner'].with_user(writer)._liwan_contacts_left(former)
        self.assertEqual([order[field] for field in ADDRESSES], [self.old] * 3)

    def test_the_pay_link_keeps_working_and_nobody_new_follows(self):
        order = self.online_order()
        order.message_subscribe(self.colleague.ids)
        followers = order.message_partner_ids
        link = self.order_url(order, f'?access_token={order._portal_ensure_token()}')
        before = self.api('GET', link)
        self.assertEqual(before.status_code, 200, before.text)
        self.leave()
        after = self.api('GET', link)
        self.assertEqual((after.status_code, after.json()), (200, before.json()))
        self.assertEqual(order.message_partner_ids, followers)
        self.assertFalse(order.message_partner_ids & (self.new | self.newcomer))

    def test_the_credit_hold_at_delivery_reads_the_former_customer(self):
        if 'liwan.finance.settings' not in self.env or not hasattr(self.env['sale.order'], '_liwan_credit_bridge_active'):
            self.skipTest('liwan_sales_finance is not installed')
        company = self.env.company
        self.old.with_company(company).credit_limit = 50.0
        orders = [self.order_of() for _index in range(2)]
        for order in orders:
            order.action_confirm()
        company.account_use_credit_limit = True
        self.env['liwan.finance.settings']._liwan_ensure(company).credit_limit_block = True
        self.leave()
        with self.assertRaises(LiwanAccessRule) as caught:
            orders[0]._liwan_delivery_hold()
        self.assertEqual(caught.exception.code, 'credit_limit_hold')


class ContactDeliveriesCase(ContactOrdersCase):
    """The orders fixture plus goods that a confirmed order delivers from a warehouse."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if 'picking_ids' not in cls.env['sale.order']._fields:
            cls.skipTest(cls, 'sale_stock is not installed')
        Warehouse = cls.env['stock.warehouse']
        cls.warehouse = Warehouse.search([('company_id', '=', cls.env.company.id)], limit=1) or Warehouse.create({
            'name': 'Contact orders', 'code': 'CTO', 'company_id': cls.env.company.id,
        })
        cls.goods = cls.env['product.product'].create({
            'name': 'Goods', 'type': 'consu', 'is_storable': True, 'list_price': 10.0, 'taxes_id': [Command.clear()],
        })

    def setUp(self):
        super().setUp()
        if 'liwan.inventory.settings' in self.env:
            settings = type(self.env['liwan.inventory.settings'])
            self.patch(settings, '_liwan_delivery_pickings_enabled', lambda model, company: True)


@tagged('post_install', '-at_install', 'liwan')
class TestContactDeliveries(ContactDeliveriesCase):
    """The transfers of a confirmed order get the new delivery address and keep their state and reservations."""

    def test_open_and_done_transfers_are_readdressed_and_nothing_else_moves(self):
        self.env['stock.quant']._update_available_quantity(self.goods, self.warehouse.lot_stock_id, 4)
        order = self.order_of(
            warehouse_id=self.warehouse.id, order_line=[Command.create({'product_id': self.goods.id, 'product_uom_qty': 5})],
        )
        order.action_confirm()
        first = order.picking_ids
        first.move_ids.write({'quantity': 1, 'picked': True})
        first.with_context(skip_backorder=True).button_validate()
        rest = order.picking_ids - first
        rest.action_assign()
        self.assertEqual((first.state, rest.move_ids.state, rest.move_ids.quantity), ('done', 'partially_available', 3))
        self.reprice()
        before = {table: self.rows(table) for table in STOCK_TABLES}
        activities = self.env['mail.activity'].search_count([])
        self.leave()
        self.assertEqual(order.partner_shipping_id, self.old)
        readdressed = {'partner_id': (self.contact.id, self.old.id)}
        self.assertEqual({table: self.changes(before[table], self.rows(table)) for table in STOCK_TABLES}, {
            'stock_picking': dict.fromkeys((first | rest).ids, readdressed),
            'stock_move': dict.fromkeys((first | rest).move_ids.ids, readdressed),
            'stock_move_line': {}, 'stock_quant': {},
        })
        self.assertEqual(self.env['mail.activity'].search_count([]), activities)
        rest.move_ids.picked = True
        rest.with_context(skip_backorder=True).button_validate()
        self.assertEqual((rest.state, order.order_line.qty_delivered), ('done', 4))
