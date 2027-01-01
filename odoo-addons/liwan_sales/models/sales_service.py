# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.tools import (
    html2plaintext,
    plaintext2html,
)

from .access_service import DISCOUNTS_APPROVE, QUOTATIONS_MANAGE
from .sale_order import (
    DISCOUNT_BOUNDS,
    LINE_KINDS,
    valid_discount,
)
from .sales_settings import (
    PAYMENTS_FEATURE,
    payments_open,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_notify.models.mail_send import deliverable_email
from odoo.addons.liwan_products.models.products_service import (
    QUANTITY_BOUNDS,
    valid_quantity,
)

DISPLAY_TYPES = {'product': False, 'section': 'line_section', 'note': 'line_note'}
# The stock method of each transition of the state table (D1).
TRANSITIONS = {
    'confirm': 'action_confirm',
    'cancel': 'action_cancel',
    'reopen': 'action_draft',
    'lock': 'action_lock',
    'unlock': 'action_unlock',
}
QUIET = {'mail_auto_subscribe_no_notify': True}
# The actions an expired quotation is refused with 422 `quotation_expired`, ahead of the state table's 403.
EXPIRY_REFUSED = ('send', 'confirm')
# The actions that commit the customer to an order another application bills, never open to vendor support; sharing its
# link is refused the same way, and so is reopening a sent one, which erases the customer's answer and closes their page.
COMMITTING = ('send', 'confirm', 'cancel')


def _invalid(field, message):
    code = 'invalid'
    raise LiwanAccessRule(code, message, field=field, status=422)


def _invalid_code(code, message):
    raise LiwanAccessRule(code, message, status=422)


def _forbidden(message, field=None, details=None):
    code = 'forbidden'
    raise LiwanAccessRule(code, message, field=field, status=403, details=details)


class LiwanSalesService(models.AbstractModel):
    """The write side of Sales: staff quotations on stock ``sale.order``.

    Callers pass values already parsed by ``serializers/order.py``. A line entry is
    ``{index, id, kind, product_id, name, quantity, discount}``. Every refusal is a ``LiwanAccessRule``.
    """

    _name = 'liwan.sales.service'
    _description = 'LiwanOS Sales service'

    # ---- documents ----

    @api.model
    def _liwan_order(self, order_id):
        """The order ``order_id`` the caller reads in the working company, else 404."""
        domain = self.env['liwan.sales.visibility']._liwan_domain(self.env.user)
        order = self.env['sale.order'].search([*domain, ('id', '=', order_id)], limit=1)
        if not order:
            code = 'not_found'
            raise LiwanAccessRule(code, 'order not found', status=404)
        return order

    @api.model
    def _liwan_writable(self, order_id, action):
        """The order, once the caller may do ``action`` on it: 404 unreadable, 403 ``forbidden`` not theirs to write,
        403 ``support_cannot_decide`` for vendor support on a ``COMMITTING`` action, or the reopen of a sent one, of an order
        another application bills,
        422 ``quotation_expired`` (before any answered check), 409 ``quotation_answered`` and last 403
        ``transition_forbidden`` when the state table refuses the move. The 409 applies only to a caller for whom
        refusing the resend is the sole reason send is not offered; one who lacks the send capability gets the 403."""
        order = self._liwan_order(order_id)
        self.env['liwan.sales.visibility']._liwan_check_write(order, self.env.user)
        if action in COMMITTING or (action == 'reopen' and order.state == 'sent'):
            order._liwan_require_committer()
        if action in EXPIRY_REFUSED and order.is_expired:
            _invalid_code('quotation_expired', 'the quotation has expired; reopen it and extend its validity date')
        if action == 'send' and order._liwan_resend_blocked(self.env.user):
            code = 'quotation_answered'
            raise LiwanAccessRule(code, 'the customer has answered this quotation; reopen it before sending it again', status=409)
        if not order._liwan_actions(self.env.user)[action]:
            code = 'transition_forbidden'
            raise LiwanAccessRule(code, f'{action} is not allowed in this state', status=403)
        return order

    @api.model
    def _liwan_create(self, values):
        """A draft staff quotation of the working company from parsed ``values``. One vendor support writes has the salesperson
        it names, else none: it is nobody's salesperson itself."""
        company = self.env.company
        customer = self._liwan_customer(values['customer_id'], company)
        support = self.env['liwan.access.service']._liwan_is_vendor_support(self.env.user)
        seller = self.env['res.users'] if support else self.env.user
        salesperson = self._liwan_salesperson(values.get('salesperson_id'), company, seller)
        settings = self.env['liwan.sales.settings']._liwan_current()
        if 'template_id' in values:
            # What the body leaves out, the template gives: its lines, its terms and its validity days.
            values = {**self.env['liwan.sales.template']._liwan_start(values['template_id'], company), **values}
        plan = self._liwan_line_plan(values['lines'], self.env['sale.order.line'], company, customer)
        if 'validity_date' in values:
            validity = self._liwan_validity(values['validity_date'])
        else:
            days = values.get('validity_days', settings.validity_days)
            validity = fields.Date.context_today(self) + timedelta(days=days) if days else False
        # Stock defaults the validity, the note and the signature from the company: each is written here.
        order = self.env['sale.order'].with_context(**QUIET).create({
            'partner_id': customer.id,
            'company_id': company.id,
            'user_id': salesperson.id,
            'liwan_staff_document': True,
            'require_signature': False,
            'require_payment': False,
            'validity_date': validity,
            'note': self._liwan_note(values.get('terms', settings.default_terms)),
        })
        self._liwan_write_lines(order, plan)
        self._liwan_write_payment(order, values.get('payment', {}), creating=True)
        return order

    @api.model
    def _liwan_write_payment(self, order, extras, creating=False):
        """Apply the parsed ``payment`` keys of a write to ``order``, once its lines are saved: how the quotation asks to be
        paid, the staff's choice when they made one, else (on create) the tenant's default, which is ``off`` while the
        tenant cannot take payments. A choice other than ``off`` needs online payments."""
        if not extras and not creating:
            return
        settings = self.env['liwan.sales.settings']._liwan_current()
        mode = extras.get('payment_to_confirm')
        if not mode:
            mode = settings.payment_to_confirm if creating else order._liwan_payment_mode()
        if 'prepayment_percent' in extras:
            percent = extras['prepayment_percent']
        elif not creating and order._liwan_payment_mode() == 'percent':
            percent = order._liwan_payment_percent()
        else:
            # A quotation that did not ask for a part yet takes the tenant's percentage, never the 100 of ``full``.
            percent = settings.prepayment_percent
        if 'prepayment_percent' in extras and mode != 'percent':
            code = 'invalid'
            raise LiwanAccessRule(code, 'the percentage applies only when the customer pays a part', field='prepayment_percent', status=422)
        if mode != 'off':
            if extras:
                self.env['liwan.entitlement.service'].require(PAYMENTS_FEATURE)
            elif not payments_open(self.env):
                mode = 'off'
        order.with_context(**QUIET).write(self._liwan_payment_values(mode, percent))

    @api.model
    def _liwan_payment_values(self, mode, percent):
        """The stock fields that make a quotation ask for ``mode``: all of it, ``percent`` of it, or no payment."""
        if mode == 'off':
            return {'require_payment': False}
        return {'require_payment': True, 'prepayment_percent': 1.0 if mode == 'full' else percent / 100}

    @api.model
    def _liwan_require_payer_kept(self, order_id, customer_id):
        """422 ``invalid`` on ``customer_id`` when it changes the customer of a staff quotation that holds a payment: the
        money belongs to the payer."""
        order = self._liwan_order(order_id)
        if order.liwan_staff_document and order.partner_id.id != customer_id and order._liwan_holds_money():
            code = 'invalid'
            raise LiwanAccessRule(code, 'this quotation holds a payment from its customer; the customer cannot change', field='customer_id', status=422)

    @api.model
    def _liwan_update(self, order_id, values):
        """Write parsed ``values`` on the caller's draft ``order_id``; ``lines`` replaces the whole list. A draft that holds
        money keeps its customer; its lines and percentage stay editable and the customer answers the new terms again. An
        unassigned draft stays unassigned, whoever its new customer belongs to, unless ``salesperson_id`` assigns it."""
        if 'customer_id' in values:
            self._liwan_require_payer_kept(order_id, values['customer_id'])
        order = self._liwan_writable(order_id, 'edit')
        header = {}
        if 'salesperson_id' in values:
            header['user_id'] = self._liwan_salesperson(values['salesperson_id'], order.company_id, order.user_id).id
        customer = order.partner_id
        if 'customer_id' in values:
            customer = self._liwan_customer(values['customer_id'], order.company_id)
        retax = customer != order.partner_id
        # Stock derives the addresses, price list and terms again from a written customer, the same one included. Its
        # salesperson is not derived again: ``sale.order._compute_user_id`` keeps a saved order's, or leaves it without one.
        if retax:
            header['partner_id'] = customer.id
        # An edit that leaves the stored date as it is saves even after the date has passed; only a changed date is checked.
        if 'validity_date' in values and (values['validity_date'] or False) != (order.validity_date or False):
            header['validity_date'] = self._liwan_validity(values['validity_date'])
        if 'terms' in values:
            header['note'] = self._liwan_note(values['terms'])
        plan = None
        if 'lines' in values:
            plan = self._liwan_line_plan(values['lines'], order._liwan_lines(), order.company_id, customer)
        if header:
            order.with_context(**QUIET).write(header)
        self._liwan_write_lines(order, plan, retax=retax)
        self._liwan_write_payment(order, values.get('payment', {}))
        return order

    @api.model
    def _liwan_refund(self, order_id, amount, reference):
        """Record ``amount`` refunded at the gateway under ``reference`` for the caller's staff quotation ``order_id``.

        Sales decides who reaches the document (404 unreadable, 403 not theirs to change or not a staff document); the
        payments service checks ``payments.refund`` in the order's company and the amount, and records the refund.
        """
        order = self._liwan_order(order_id)
        self.env['liwan.sales.visibility']._liwan_check_write(order, self.env.user)
        self.env['liwan.payments.service']._liwan_record_refund(order, amount, reference)
        order.invalidate_recordset()
        return order

    @api.model
    def _liwan_transition(self, order_id, action):
        """Move the order by the stock method of ``action`` (``TRANSITIONS``), in the caller's environment."""
        return self._liwan_move(self._liwan_writable(order_id, action), action)

    @api.model
    def _liwan_move(self, order, action):
        """Move ``order`` by ``action`` once the caller's checks have passed: the one path a staff move and the
        customer's confirming acceptance share. Stock sends no confirmation mail from it. A reopen leaves no answer. What the
        order received before a confirmation is billed after it."""
        if action == 'confirm':
            self._liwan_require_product_line(order)
        getattr(order, TRANSITIONS[action])()
        if action == 'confirm':
            order._liwan_bill_receipts()
        if action == 'reopen':
            order._liwan_forget_answer()
        return order

    @api.model
    def _liwan_answer_snapshot(self):
        """The customer-answer settings copied onto a quotation when it is first shared or sent."""
        settings = self.env['liwan.sales.settings']._liwan_current()
        return {
            'liwan_answer_mode': settings.customer_answer,
            'liwan_acceptance_confirms': settings.acceptance_confirms,
            'liwan_signature_methods': settings.signature_methods,
            'require_signature': settings.customer_answer == 'accept_and_sign',
        }

    @api.model
    def _liwan_send(self, order_id):
        """Send the draft or sent ``order_id`` to its customer, again when it was sent before.

        Moves a draft to ``sent``, copies the settings of the customer's answer onto the order (clearing any earlier
        answer and signature; 409 ``quotation_answered`` first when the tenant refuses to resend an answered one), makes the access token and queues the e-mail with the PDF and the link of the public page.
        """
        order = self._liwan_writable(order_id, 'send')
        if not deliverable_email(order.partner_id.email):
            _invalid_code('customer_email_missing', 'the customer has no usable e-mail address')
        self._liwan_require_product_line(order)
        self._liwan_require_invoicing(order)
        sender, refusal = self.env['liwan.mail.send']._liwan_sender_or_refusal()
        if refusal:
            raise LiwanAccessRule(refusal.code, f'the quotation cannot be mailed: {refusal}', status=503)
        if not sender:
            code = 'mail_unavailable'
            raise LiwanAccessRule(code, 'no sender address is configured, the quotation cannot be mailed', status=503)
        order = order.with_context(**QUIET)
        order._liwan_renew_link()
        order._liwan_forget_answer(self._liwan_answer_snapshot())
        if order.state == 'draft':
            order.action_quotation_sent()
        order._portal_ensure_token()
        self.env['liwan.sales.document']._liwan_queue_mail(order)
        return order

    @api.model
    def _liwan_share_link(self, order_id):
        """The customer's public quotation path for ``order_id`` (``/quote/<id>?access_token=<token>``), without mailing.

        404 unreadable, 403 ``forbidden`` not a staff document the caller owns or may assign, 403
        ``support_cannot_decide`` for vendor support on an order another application bills, 403
        ``transition_forbidden`` when cancelled, 422 ``quotation_expired`` on an expired draft and 422 ``invalid`` on
        ``lines`` when a draft has no product line. 422 ``invalid`` with a reason when it awaits an online payment that could
        not be invoiced (``_liwan_require_invoicing``). A draft is moved to ``sent`` with the current answer settings so the
        public page opens; a sent or confirmed order keeps its existing state, answer and snapshot (a directly confirmed
        order without a snapshot gets ``none`` so its read-only page opens). No e-mail is queued.
        """
        order = self._liwan_order(order_id)
        self.env['liwan.sales.visibility']._liwan_check_write(order, self.env.user)
        order._liwan_require_committer()
        if order.state == 'cancel':
            code = 'transition_forbidden'
            raise LiwanAccessRule(code, 'a cancelled quotation cannot be shared', status=403)
        order = order.with_context(**QUIET)
        if order.state == 'draft':
            if order.is_expired:
                _invalid_code('quotation_expired', 'the quotation has expired; extend its validity date before sharing')
            self._liwan_require_product_line(order)
        self._liwan_require_invoicing(order)
        if order.state == 'draft':
            order._liwan_renew_link()
            order._liwan_forget_answer(self._liwan_answer_snapshot())
            order.action_quotation_sent()
        elif not order.liwan_answer_mode:
            order._liwan_renew_link()
            order.write(self._liwan_answer_snapshot() if order.state == 'sent' else {'liwan_answer_mode': 'none'})
        token = order._portal_ensure_token()
        return f'/quote/{order.id}?access_token={token}'

    @api.model
    def _liwan_require_invoicing(self, order):
        """Refuse to give the customer ``order`` while it asks for an online payment that could not be invoiced: the payments
        service raises ``InvoicingRefused``, whose reason staff read."""
        if order._liwan_awaits_payment() and payments_open(self.env):
            self.env['liwan.payments.service']._liwan_require_order_invoicing(order.company_id, order.partner_id)

    @api.model
    def _liwan_require_product_line(self, order):
        if not order._liwan_lines().filtered(lambda line: not line.display_type):
            _invalid('lines', 'an order needs a product line to be confirmed or sent')

    @api.model
    def _liwan_duplicate(self, order_id):
        """A new draft of the caller built from the readable order ``order_id`` through the create path (D9).

        A product line of quantity zero is a removed line and is skipped; every other copied quantity and discount meets
        the bounds of a write, and a combo line is refused (422 on its ``product_id``).
        """
        source = self._liwan_order(order_id)
        lines = source._get_copiable_order_lines().filtered(
            lambda line: not line._is_global_discount() and (line.display_type or line.product_uom_qty),
        )
        entries = []
        for index, line in enumerate(lines):
            entry = {'index': index, 'id': None, 'kind': LINE_KINDS[line.display_type], 'name': line.name}
            if entry['kind'] == 'product':
                field = f'lines.{index}'
                if line.combo_item_id or line.product_id.type == 'combo':
                    _invalid(f'{field}.product_id', 'a combo line cannot be duplicated')
                if not valid_quantity(line.product_uom_qty):
                    _invalid(f'{field}.quantity', QUANTITY_BOUNDS)
                if not valid_discount(line.discount):
                    _invalid(f'{field}.discount_percent', DISCOUNT_BOUNDS)
                entry.update(
                    product_id=line.product_id.product_tmpl_id.id, quantity=line.product_uom_qty, discount=line.discount,
                )
            entries.append(entry)
        terms = html2plaintext(source.note) if source.note else ''
        return self._liwan_create({'customer_id': source.partner_id.id, 'lines': entries, 'terms': terms})

    @api.model
    def _liwan_assign(self, order_id, salesperson_id):
        """Give the staff document ``order_id`` to ``salesperson_id``, in any state."""
        order = self._liwan_writable(order_id, 'assign')
        salesperson = self._liwan_eligible(salesperson_id, order.company_id)
        order.with_context(**QUIET).write({'user_id': salesperson.id})
        return order

    # ---- people ----

    @api.model
    def _liwan_salespeople(self, company, query=None):
        """The internal users of ``company`` who hold ``sales.quotations.manage`` there, by name."""
        return self.env['liwan.access.service']._liwan_users_with_capability(company, QUOTATIONS_MANAGE, query)

    @api.model
    def _liwan_eligible(self, user_id, company):
        """The salesperson ``user_id`` when they may own a quotation of ``company``, else 422."""
        user = self._liwan_salespeople(company).filtered(lambda salesperson: salesperson.id == user_id)
        if not user:
            _invalid('salesperson_id', 'the salesperson does not manage quotations in this company')
        return user

    @api.model
    def _liwan_salesperson(self, user_id, company, current):
        """The salesperson a write gives the document: ``current`` unless another is named, which needs assign."""
        if user_id is None or user_id == current.id:
            return current
        if not self.env['liwan.sales.visibility']._liwan_can_assign(self.env.user, company):
            _forbidden('only an assign holder names another salesperson', field='salesperson_id')
        return self._liwan_eligible(user_id, company)

    # ---- values ----

    @api.model
    def _liwan_customer(self, customer_id, company):
        """The customer service's party ``customer_id`` usable in ``company``, else 422 on ``customer_id``."""
        try:
            customer = self.env['liwan.customers.service']._liwan_resolve(customer_id=customer_id)
        except LiwanAccessRule as error:
            if error.status == 404:
                _invalid('customer_id', 'the customer does not exist')
            raise
        if customer.company_id and customer.company_id not in company.parent_ids:
            _invalid('customer_id', 'the customer belongs to another company')
        return customer

    @api.model
    def _liwan_validity(self, value):
        if value and value < fields.Date.context_today(self):
            _invalid('validity_date', 'the validity date is in the past')
        return value or False

    @api.model
    def _liwan_note(self, text):
        return plaintext2html(text) if text else ''

    # ---- lines ----

    @api.model
    def _liwan_line_plan(self, entries, existing, company, customer):
        """``[(line or None, vals)]`` for the line ``entries`` after every check, ``existing`` being the order's
        lines. Every product line write carries ``price_unit`` (D6): stock would otherwise reprice it from the list
        price on a quantity change."""
        limit = self.env['liwan.sales.settings']._liwan_current().discount_limit_percent
        approves = DISCOUNTS_APPROVE in self.env['liwan.sales.visibility']._liwan_keys(self.env.user, company)
        plan = []
        seen = set()
        for sequence, entry in enumerate(entries):
            field = f"lines.{entry['index']}"
            line = self._liwan_known_line(entry, existing, seen, field)
            vals = {'sequence': sequence}
            if entry['name']:
                vals['name'] = entry['name']
            if entry['kind'] != 'product':
                if not line:
                    vals['display_type'] = DISPLAY_TYPES[entry['kind']]
                plan.append((line, vals))
                continue
            # A saved line keeps the product it already carries after that product was archived; every other line
            # takes an active one alone (the rule of `liwan.products.service._liwan_usable_product`). It keeps the
            # line's own variant too: ``product_variant_id`` reads active variants only.
            kept = bool(line and line.product_id and line.product_id.product_tmpl_id.id == entry['product_id'])
            product = self.env['liwan.products.service']._liwan_usable_product(
                entry['product_id'], company, f'{field}.product_id', include_archived=kept,
            )
            variant = line.product_id if kept else product.product_variant_id
            vals.update(product_uom_qty=entry['quantity'], discount=entry['discount'])
            if line and line.product_id == variant:
                vals['price_unit'] = line.price_unit
            else:
                price = self.env['liwan.products.service']._liwan_price(
                    product, quantity=entry['quantity'], company=company, customer=customer,
                )
                vals.update(product_id=variant.id, price_unit=price['unit_price'])
            # A stored discount above the limit stays only on a line left as it was (D7); any edited line is checked.
            unchanged = line and (line.product_id, line.product_uom_qty, line.discount) == (
                variant, entry['quantity'], entry['discount'],
            )
            if limit and entry['discount'] > limit and not unchanged:
                self.env['liwan.access.service']._liwan_require_decider()
                if not approves:
                    _forbidden(
                        f'a discount above {limit}% needs {DISCOUNTS_APPROVE}', field=f'{field}.discount_percent',
                        details={'reason': 'discount_above_limit'},
                    )
            plan.append((line, vals))
        return plan

    @api.model
    def _liwan_known_line(self, entry, existing, seen, field):
        """The existing line an entry names by ``id`` (None for a new one), else 422."""
        if entry['id'] is None:
            return None
        line = existing.filtered(lambda candidate: candidate.id == entry['id'])
        if not line or entry['id'] in seen:
            _invalid(f'{field}.id', 'the line is not a line of this order')
        seen.add(entry['id'])
        if LINE_KINDS[line.display_type] != entry['kind']:
            _invalid(f'{field}.kind', 'the kind of a line cannot change')
        return line

    @api.model
    def _liwan_write_lines(self, order, plan, retax=False):
        """Apply ``plan`` (None: keep the lines) and, with ``retax``, recompute the lines' taxes.

        D17: elevated with the order's company, because a branch session cannot write ``sale.order.line.tax_ids``
        (the branch fence hides the root's ``account.tax``). Only called after the caller's capability, visibility,
        ownership, state, customer, product and discount checks. Records go back in the caller's environment.
        """
        elevated = order.sudo().with_company(order.company_id)
        if plan is not None:
            kept = {line.id for line, _vals in plan if line}
            (elevated._liwan_lines().filtered(lambda line: line.id not in kept)).unlink()
            Line = elevated.env['sale.order.line']
            for line, vals in plan:
                if line:
                    line.with_env(elevated.env).write(vals)
                else:
                    Line.create({**vals, 'order_id': order.id})
        if retax:
            elevated._recompute_taxes()
        elevated.env.flush_all()
        order.invalidate_recordset()
        order.order_line.invalidate_recordset()
        return order
