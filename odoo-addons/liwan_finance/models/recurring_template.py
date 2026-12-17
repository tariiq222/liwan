# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The OCA template engine with an arithmetic-only expression vocabulary."""
import ast
import math

from odoo import api, models
from odoo.exceptions import UserError, ValidationError

from .posting_gate import PostingRefused, require_balanced


def valid_formula(formula, sequence, sequences):
    if not isinstance(formula, str) or not formula or len(formula) > 200:
        return False
    try:
        tree = ast.parse(formula, mode='eval')
    except (ValueError, SyntaxError):
        return False
    names = {f'L{n}' for n in sequences if 0 < n < sequence}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id not in names:
                return False
        elif isinstance(node, ast.Constant):
            if type(node.value) not in (int, float) or not math.isfinite(node.value):
                return False
        elif not isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.USub, ast.UAdd, ast.Load)):
            return False
    return True


class AccountMoveTemplateLine(models.Model):
    _inherit = 'account.move.template.line'

    @api.constrains('type', 'python_code', 'sequence', 'template_id')
    def _liwan_validate_formula(self):
        for template in self.template_id:
            sequences = template.line_ids.mapped('sequence')
            for line in template.line_ids:
                if line.type == 'computed' and not valid_formula(line.python_code, line.sequence, sequences):
                    raise ValidationError(self.env._('Use only arithmetic and references to earlier lines.'))


class AccountMoveTemplate(models.Model):
    _inherit = 'account.move.template'

    def _liwan_generate_entry(self, day, ref, partner, amounts):
        self.ensure_one()
        self.line_ids._liwan_validate_formula()
        inputs = self.line_ids.filtered(lambda line: line.type == 'input')
        if set(amounts) != set(inputs.mapped('sequence')):
            raise PostingRefused(self.env._('Enter one amount for each input line.'), 'template_amounts_mismatch', 'amounts')
        currency = self.company_id.currency_id
        amounts = {key: currency.round(value) for key, value in amounts.items()}
        try:
            computed = self.compute_lines(amounts.copy())
        except (UserError, ArithmeticError, ValueError) as error:
            raise PostingRefused(str(error), 'invalid', 'amounts') from error
        totals = []
        for line in self.line_ids:
            value = computed[line.sequence]
            if not math.isfinite(value) or abs(value) >= 10 ** 12:
                raise PostingRefused(self.env._('The computed amount is too large.'), 'invalid', 'amounts')
            if value < 0:
                raise PostingRefused(self.env._('Computed amounts cannot be negative.'), 'invalid', 'amounts')
            totals.append({'debit': value if line.move_line_type == 'dr' else 0, 'credit': value if line.move_line_type == 'cr' else 0})
        require_balanced(totals, self.company_id)
        wizard = self.env['account.move.template.run'].with_context(overwrite={}).create({
            'template_id': self.id, 'company_id': self.company_id.id, 'partner_id': partner.id, 'date': day,
        })
        action = wizard.load_lines()
        if inputs:
            for line in wizard.line_ids:
                line.amount = amounts[line.sequence]
            if ref is not None:
                wizard.ref = ref
            action = wizard.generate_move()
        move = self.env['account.move'].browse(action['res_id'])
        if not inputs and ref is not None:
            move.ref = ref or False
        return move
