# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import api, models
from odoo.exceptions import UserError

VAT_RETURN = 'l10n_sa.tax_report_vat_filing'
TERM = re.compile(r'([+-]?)\s*(sa_\d+)\.(base|tax)')
COLUMNS = ('base', 'tax')
# Stock ships box 2 (private healthcare, private education, first house to citizens) as ``2(B)`` while every other sales
# box starts with a minus, so its sales came out negative and total sales (box 6) short by twice their amount. The sign is
# keyed to the box: it stays right when stock adds the minus. Remove when ``test_stock_box_2_still_lacks_the_minus`` fails:
# the formula alone is enough then (docs/odoo-update-assessment.md, section 9).
SALES_BOX_WITHOUT_MINUS = 'sa_2'


class LiwanFinanceVatReturn(models.AbstractModel):
    """The boxes of the Saudi VAT return, evaluated from the tax tags of the journal items.

    The return itself (``l10n_sa.tax_report_vat_filing``) is only data in Community: the engine that evaluates its tag and
    aggregation expressions ships with Enterprise. This model reads that same data and applies the engine's rule for a tag
    expression: the balance of the posted items that carry the tag, negated when the formula starts with a minus (so sales,
    which are credits, come out positive; ``_liwan_tag_sign`` corrects the one sales box stock leaves without it).
    Aggregation boxes (totals, net VAT) add and subtract boxes by their code. Every figure can be opened down to the items
    behind it with ``_liwan_items``.

    Producing the figures is not filing the return: that is done by the taxpayer on the ZATCA portal, after review.
    """
    _name = 'liwan.finance.vat.return'
    _description = 'LiwanOS finance VAT return'

    @api.model
    def _liwan_lines(self):
        report = self.env.ref(VAT_RETURN, raise_if_not_found=False)
        if not report:
            raise UserError(self.env._('The Saudi VAT return definition is not installed.'))
        return report.line_ids.sorted('sequence')

    @api.model
    def _liwan_tag_domain(self, expression, company, date_from, date_to):
        """The posted items of ``company`` in the period that carry a tag of the tag expression."""
        tags = expression._get_matching_tags()
        return [
            ('company_id', '=', company.id), ('parent_state', '=', 'posted'),
            ('date', '>=', date_from), ('date', '<=', date_to), ('tax_tag_ids', 'in', tags.ids),
        ], tags

    @api.model
    def _liwan_tag_sign(self, expression):
        """The sign a tag expression gives to a balance, for the box and for the items behind it."""
        negated = expression.formula.startswith('-') or expression.report_line_id.code == SALES_BOX_WITHOUT_MINUS
        return -1 if negated else 1

    @api.model
    def _liwan_tag_amount(self, expression, company, date_from, date_to):
        """The balance of the posted items that carry a tag of ``expression``, counted once per item.

        The domain selects the items carrying any matching tag, so summing the items themselves counts one membership
        per line however many of its tags match. Summing per tag instead would count a line once per matching tag.
        """
        domain, tags = self._liwan_tag_domain(expression, company, date_from, date_to)
        if not tags:
            return 0.0
        # One sum over the items themselves: a line carrying several matching tags is still one item.
        ((total,),) = self.env['account.move.line']._read_group(domain, [], ['balance:sum'])
        return company.currency_id.round((total or 0.0) * self._liwan_tag_sign(expression))

    @api.model
    def _liwan_vat_return(self, company, date_from, date_to):
        """``[box]`` in the return's order; a box is ``{code, name, base, tax}`` with ``None`` for a column it does not have."""
        figures = {}
        boxes = []
        for line in self._liwan_lines():
            if not line.code:
                continue
            box = {'code': line.code, 'name': line.name, 'base': None, 'tax': None, 'sources': []}
            for expression in line.expression_ids:
                if expression.label not in COLUMNS:
                    continue
                if expression.engine == 'tax_tags':
                    box[expression.label] = self._liwan_tag_amount(expression, company, date_from, date_to)
                    box['sources'].append(expression.label)
                elif expression.engine == 'aggregation':
                    value = 0.0
                    for sign, code, column in TERM.findall(expression.formula):
                        value += (-1 if sign == '-' else 1) * (figures.get((code, column)) or 0.0)
                    box[expression.label] = company.currency_id.round(value)
            for column in COLUMNS:
                figures[line.code, column] = box[column]
            boxes.append(box)
        return boxes

    @api.model
    def _liwan_items(self, company, code, column, date_from, date_to):
        """The journal items behind a tag box column, as ``[(item, signed amount)]`` (empty for an aggregation box)."""
        line = self._liwan_lines().filtered(lambda item: item.code == code)
        expression = line.expression_ids.filtered(lambda item: item.label == column and item.engine == 'tax_tags')
        if not expression:
            return []
        domain, tags = self._liwan_tag_domain(expression, company, date_from, date_to)
        if not tags:
            return []
        sign = self._liwan_tag_sign(expression)
        items = self.env['account.move.line'].search(domain, order='date, id')
        # Membership counts once: a line belongs to the box whether it carries one matching tag or several, so its
        # balance is never multiplied by the number of matching tags. The domain above already selects only those lines.
        return [(item, company.currency_id.round(item.balance * sign)) for item in items]
