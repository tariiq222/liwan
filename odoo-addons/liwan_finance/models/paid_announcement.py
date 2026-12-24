# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.fields import Domain


class LiwanFinancePaidAnnouncement(models.Model):
    """What ``finance.invoice.paid`` said about one customer invoice, stored once and never changed.

    ``account.move._liwan_announce_paid`` writes it in the transaction that claims the invoice, whether anybody listens or
    not, and the event is built from it. The pull of paid invoices serves the same rows, so a lost event is repaired with
    the same content whatever happens to the invoice, its products or its customer afterwards. No ACL row grants a write
    or a create. Invoices announced before this model existed have no row.

    ``customer_external_ref`` is a copy of a text a user typed on ``commercial_partner_id``, the commercial party of the
    invoice when it was announced. The invoice may name another party later (reset to draft and changed, or its customer
    became a contact of another one), so the party is stored here: the row goes with the erase of that party
    (``privacy_hooks.py``) and with its deletion, since the copied text must not outlive it. Otherwise a row lives as long
    as its invoice.
    """
    _name = 'liwan.finance.paid.announcement'
    _description = 'LiwanOS paid invoice announcement'
    _liwan_scope = 'company'
    _order = 'id desc'

    move_id = fields.Many2one('account.move', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='move_id.company_id', store=True, precompute=True, required=True)
    # The claim of the invoice, in whole seconds: the cursor of the pull round-trips.
    announced_at = fields.Datetime(related='move_id.liwan_paid_announced_at', store=True, precompute=True, required=True)
    commercial_partner_id = fields.Many2one('res.partner', required=True, readonly=True, index=True, ondelete='cascade')
    customer_external_ref = fields.Char(readonly=True)
    line_ids = fields.One2many('liwan.finance.paid.announcement.line', 'announcement_id', readonly=True)

    _move_unique = models.Constraint('UNIQUE(move_id)', 'An invoice is announced once.')
    _pull_index = models.Index('(company_id, announced_at, move_id)')

    @api.model
    def _liwan_pull_announcements(self, updated_since, after_id, limit):
        """``(announcements, total)``: the page of the keyset pull. The rows are those after the cursor
        ``(updated_since, after_id)`` in the order ``(announced_at, invoice id)``, at most ``limit``; ``total`` counts every
        row after the cursor, not only the page. Which rows are visible is the caller's record rule."""
        tied = Domain('announced_at', '=', updated_since)
        if after_id:
            # Without a cursor id the whole instant follows; a many2one compared with 0 would be compared with NULL.
            tied &= Domain('move_id', '>', after_id)
        domain = Domain('announced_at', '>', updated_since) | tied
        # ``move_id`` alone would sort by the order of account.move (newest date first), not by the invoice id.
        page = self.search(domain, order='announced_at, move_id.id', limit=limit)
        return page, self.search_count(domain)


class LiwanFinancePaidAnnouncementLine(models.Model):
    """One entry of ``lines``. A receiver knows it by the invoice and ``position``, its 0-based index."""
    _name = 'liwan.finance.paid.announcement.line'
    _description = 'LiwanOS paid invoice announcement line'
    _liwan_scope = 'company'
    _order = 'position'

    announcement_id = fields.Many2one('liwan.finance.paid.announcement', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='announcement_id.company_id', store=True, precompute=True, required=True, index=True)
    position = fields.Integer(required=True)
    product_code = fields.Char()
    # Rounded when it was announced; no ``digits``, so a precision changed later does not alter it.
    quantity = fields.Float(required=True)

    _position_unique = models.Constraint('UNIQUE(announcement_id, position)', 'A position is used once in an announcement.')
    _position_not_negative = models.Constraint('CHECK(position >= 0)', 'A position starts at 0.')
    _quantity_positive = models.Constraint('CHECK(quantity > 0)', 'An announced quantity is above zero.')
