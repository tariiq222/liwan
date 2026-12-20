# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools import plaintext2html

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

REPORT = 'liwan_purchase.action_report_purchase_order'
# wkhtmltopdf states in which the PDF cannot be produced (the others are quality warnings).
PDF_BROKEN_STATES = ('install', 'broken')
PDF_LANGUAGES = ('ar', 'en')
UNSAFE_FILENAME_CHARS = re.compile(r'[\x00-\x1f\x7f"\\/]+')
QUIET = {'mail_auto_subscribe_no_notify': True}


def _invalid(field, message, code='invalid'):
    raise LiwanAccessRule(code, message, field=field, status=422)


def _refuse(code, message):
    raise LiwanAccessRule(code, message, status=422)


class LiwanPurchaseOrderService(models.AbstractModel):
    """The write side of Purchasing: purchase orders on stock ``purchase.order``, from a draft to a confirmed or
    cancelled order.

    Callers pass values already parsed by ``serializers/orders.py``. A line entry is
    ``{index, id, product_id, name, quantity, unit_price}``. Every refusal is a ``LiwanAccessRule``. Everything runs as
    the caller: no elevation, so a refusal of stock's access rules is a refusal of the caller.
    """

    _name = 'liwan.purchase.order.service'
    _description = 'LiwanOS Purchasing order service'

    # ---- reads ----

    @api.model
    def _liwan_domain(self):
        """The orders of the working company, which every holder of ``purchase.orders.read`` reads."""
        return [('company_id', '=', self.env.company.id)]

    @api.model
    def _liwan_order(self, order_id):
        """The order ``order_id`` the caller reads in the working company, else 404."""
        order = self.env['purchase.order'].search([*self._liwan_domain(), ('id', '=', order_id)], limit=1)
        if not order:
            code = 'not_found'
            raise LiwanAccessRule(code, 'order not found', status=404)
        return order

    @api.model
    def _liwan_locked(self, order_id, revision):
        """The order locked, once ``revision`` is the stored one (404 unreadable, 409 busy or changed)."""
        return self._liwan_order(order_id)._liwan_lock(revision)

    @api.model
    def _liwan_list(self, filters, limit, offset):
        """``(orders, total)`` of the caller's working company matching the parsed ``filters``, newest first."""
        domain = Domain(self._liwan_domain()) & filters
        orders = self.env['purchase.order']
        return orders.search(domain, order='date_order desc, id desc', limit=limit, offset=offset), orders.search_count(domain)

    # ---- writes ----

    @api.model
    def _liwan_create(self, values):
        """A draft order of the working company from parsed ``values`` (``vendor_id`` and the optional header and lines)."""
        company = self.env.company
        vendor = self._liwan_vendor(values['vendor_id'], company)
        header = {'partner_id': vendor.id, 'company_id': company.id, 'user_id': self.env.user.id}
        header.update(self._liwan_header_values(values))
        order = self.env['purchase.order'].with_context(**QUIET).create(header)
        self._liwan_write_lines(order, values.get('lines', []))
        self._liwan_write_expected_date(order, values)
        return order

    @api.model
    def _liwan_update(self, order_id, values):
        """Write the parsed ``values`` on the draft ``order_id`` read at ``values['revision']``; ``lines`` replaces the
        whole list. 409 on a stale revision, 422 ``approval_frozen`` once the order went to approval and 422
        ``invalid_state`` once it is confirmed or cancelled."""
        order = self._liwan_locked(order_id, values['revision'])
        self._liwan_require_editable(order)
        header = self._liwan_header_values(values)
        if 'vendor_id' in values:
            header['partner_id'] = self._liwan_vendor(values['vendor_id'], order.company_id).id
        if header:
            order.with_context(**QUIET).write(header)
        if 'lines' in values:
            self._liwan_write_lines(order, values['lines'])
        self._liwan_write_expected_date(order, values)
        order._liwan_bump_revision()
        return order

    @api.model
    def _liwan_confirm(self, order_id, revision):
        """Confirm the order the buyer reads at ``revision``: an order that needs no approval, or whose approval is
        stamped, becomes a purchase order and its goods lines get their receipt."""
        order = self._liwan_locked(order_id, revision)
        wire = order._liwan_wire_state()
        if wire in ('confirmed', 'cancelled'):
            _refuse('invalid_state', f'a {wire} order cannot be confirmed')
        if not order._liwan_product_lines():
            _invalid('lines', 'an order needs a product line to be confirmed')
        order._liwan_require_approval_stamp()
        order.button_confirm()
        if order.state != 'purchase':
            _refuse('invalid_state', 'the order could not be confirmed')
        order._liwan_bump_revision()
        order.message_post(body=self.env._('Confirmed.'))
        return order

    @api.model
    def _liwan_cancel(self, order_id, revision):
        """Cancel the order: a draft or an approved order, or a confirmed one with nothing received and no bill (422
        ``already_received`` or ``has_bills``); its waiting receipts are cancelled with it."""
        order = self._liwan_locked(order_id, revision)
        wire = order._liwan_wire_state()
        if wire == 'cancelled':
            _refuse('invalid_state', 'the order is already cancelled')
        if wire == 'pending_approval':
            _refuse('invalid_state', 'withdraw the approval request before cancelling the order')
        if wire == 'confirmed':
            if order._liwan_has_receipts():
                _refuse('already_received', 'something of this order was received; it cannot be cancelled')
            if order._liwan_has_bills():
                _refuse('has_bills', 'this order has a vendor bill; cancel the bill first')
        order._liwan_before_cancel()
        order.button_cancel()
        order._liwan_bump_revision()
        order.message_post(body=self.env._('Cancelled.'))
        return order

    # ---- values ----

    @api.model
    def _liwan_require_editable(self, order):
        wire = order._liwan_wire_state()
        if wire in ('pending_approval', 'approved'):
            _refuse('approval_frozen', 'the order is in approval and cannot be edited')
        if wire != 'draft':
            _refuse('invalid_state', f'a {wire} order cannot be edited')

    @api.model
    def _liwan_vendor(self, vendor_id, company):
        """The customers service's party ``vendor_id`` usable in ``company``, else 422 ``vendor_unavailable``."""
        try:
            vendor = self.env['liwan.customers.service']._liwan_resolve(customer_id=vendor_id)
        except LiwanAccessRule as error:
            if error.status == 404:
                _invalid('vendor_id', 'the vendor does not exist', code='vendor_unavailable')
            raise
        if vendor.company_id and vendor.company_id not in company.parent_ids:
            _invalid('vendor_id', 'the vendor belongs to another company', code='vendor_unavailable')
        return vendor

    @api.model
    def _liwan_header_values(self, values):
        """The stock fields of the parsed header keys present in ``values``."""
        header = {}
        if 'currency_id' in values:
            currency = self.env['res.currency'].search([('id', '=', values['currency_id'])], limit=1)
            if not currency:
                _invalid('currency_id', 'the currency does not exist or is not active')
            header['currency_id'] = currency.id
        if 'vendor_reference' in values:
            header['partner_ref'] = values['vendor_reference'] or False
        if 'note' in values:
            header['note'] = plaintext2html(values['note']) if values['note'] else False
        return header

    @api.model
    def _liwan_write_expected_date(self, order, values):
        """Give the order and its product lines the expected day of ``values`` (the arrival promised by the vendor)."""
        if 'expected_date' not in values:
            return
        day = values['expected_date']
        planned = fields.Datetime.to_datetime(day) if day else False
        if planned:
            order._liwan_product_lines().write({'date_planned': planned})
        order.write({'date_planned': planned})

    # ---- lines ----

    @api.model
    def _liwan_write_lines(self, order, entries):
        """Make the order's lines the product lines of ``entries``, in order: a line left out is removed, a line with an
        ``id`` is updated, one without is added.

        Every write of a product line carries its ``price_unit``: stock would otherwise reprice a line from the vendor's
        price list when its quantity changes. A new line without a price takes stock's default price. A line's
        taxes are never written: they follow the product, and the products of LiwanOS carry no purchase tax.
        """
        existing = order._liwan_product_lines()
        company = order.company_id
        plan, seen = [], set()
        for sequence, entry in enumerate(entries):
            field = f"lines.{entry['index']}"
            line = self._liwan_known_line(entry, existing, seen, field)
            kept = bool(line)
            product = self.env['liwan.products.service']._liwan_usable_product(
                entry['product_id'], company, f'{field}.product_id', include_archived=kept,
            )
            if not product.purchase_ok or product.type == 'combo':
                _invalid(f'{field}.product_id', 'the product cannot be purchased', code='product_not_purchasable')
            variant = line.product_id if line else product.product_variant_id
            if line and line.product_id.product_tmpl_id != product:
                _invalid(f'{field}.product_id', 'the product of a line cannot change; remove the line and add another')
            vals = {'sequence': sequence, 'product_qty': entry['quantity']}
            if entry['name']:
                vals['name'] = entry['name']
            if line:
                vals['price_unit'] = entry['unit_price'] if entry['unit_price'] is not None else line.price_unit
            elif entry['unit_price'] is not None:
                vals['price_unit'] = entry['unit_price']
            plan.append((line, vals, variant))
        existing.filtered(lambda line: line.id not in seen).unlink()
        Line = self.env['purchase.order.line']
        for line, vals, variant in plan:
            if line:
                line.write(vals)
            else:
                Line.create({**vals, 'order_id': order.id, 'product_id': variant.id})
        order.invalidate_recordset()
        return order

    @api.model
    def _liwan_known_line(self, entry, existing, seen, field):
        """The existing line an entry names by ``id`` (None for a new one), else 422."""
        if entry['id'] is None:
            return None
        line = existing.filtered(lambda candidate: candidate.id == entry['id'])
        if not line or entry['id'] in seen:
            _invalid(f'{field}.id', 'the line is not a line of this order')
        seen.add(entry['id'])
        return line

    # ---- documents ----

    @api.model
    def _liwan_pdf(self, order, language):
        """The purchase order report of ``order`` in ``language`` (``ar`` or ``en``), rendered as the caller.

        A missing or failing wkhtmltopdf is a 503 ``pdf_unavailable``; any other error is untouched.
        """
        reports = order.env['ir.actions.report']
        unavailable = LiwanAccessRule('pdf_unavailable', 'the PDF engine is not available, try again later', status=503)
        try:
            return reports._render_qweb_pdf(REPORT, order.ids, data={'liwan_language': language})[0]
        except OSError:
            raise unavailable from None
        except UserError:
            # Odoo raises a plain UserError both for a missing and for a failing wkhtmltopdf, so ask its state.
            if reports.get_wkhtmltopdf_state() in PDF_BROKEN_STATES:
                raise unavailable from None
            raise

    @api.model
    def _liwan_filename(self, order):
        """The report file name, safe for a header: Arabic is kept, quotes, slashes and control characters go."""
        base = UNSAFE_FILENAME_CHARS.sub('_', order.name).strip(' ._')
        return f'{base or "purchase-order"}.pdf'
