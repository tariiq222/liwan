# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import ConcurrencyError, ValidationError

from .channel import INVALID
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

NODE_KEY_PATTERN = '^[a-z][a-z0-9_]{0,31}$'
MAX_COORDINATE = 20000
MAX_KEYED_NODES = 64


class LiwanInboxBoardNode(models.Model):
    """Where a company placed one node of the auto-reply board: layout only, the automation engine never reads it.

    A fixed node is named by `key` (the web registry owns the list of keys), a rule group by its rule.
    """
    _name = 'liwan.inbox.board.node'
    _description = 'Customer Messages auto-reply board node position'
    _order = 'id'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    key = fields.Char()
    rule_id = fields.Many2one('liwan.inbox.rule', ondelete='cascade')  # indexed by _rule_unique
    # Offset of the node's centre from the board axis (positive toward the inline end), and its top edge.
    x = fields.Integer(required=True)
    y = fields.Integer(required=True)

    _owner_check = models.Constraint('CHECK ((key IS NULL) <> (rule_id IS NULL))', 'A board node is a fixed node or a rule.')
    _key_check = models.Constraint(f"CHECK (key ~ '{NODE_KEY_PATTERN}')", 'A board node key is a short lowercase name.')
    _point_check = models.Constraint(
        f'CHECK (x BETWEEN -{MAX_COORDINATE} AND {MAX_COORDINATE} AND y BETWEEN -{MAX_COORDINATE} AND {MAX_COORDINATE})',
        'A board node lies within the board.',
    )
    _company_key_unique = models.UniqueIndex('(company_id, key) WHERE key IS NOT NULL', 'A fixed node has one position per company.')
    _rule_unique = models.UniqueIndex('(rule_id) WHERE rule_id IS NOT NULL', 'A rule has one position.')

    @api.constrains('company_id', 'rule_id')
    def _check_rule_company(self):
        if any(node.rule_id and node.rule_id.company_id != node.company_id for node in self):
            raise ValidationError(self.env._('The position of a rule belongs to the company of the rule.'))

    @api.constrains('company_id', 'key')
    def _check_keyed_limit(self):
        for company in self.filtered('key').company_id:
            if self.search_count([('company_id', '=', company.id), ('key', '!=', False)]) > MAX_KEYED_NODES:
                raise LiwanAccessRule(
                    INVALID, self.env._('A board holds at most %(count)s fixed nodes.', count=MAX_KEYED_NODES), field='nodes',
                )

    @api.model
    def _liwan_layout(self):
        """The stored positions of the current company, never those of its branches."""
        return self.search([('company_id', '=', self.env.company.id)])

    @api.model
    def _liwan_place(self, points):
        """Store `points`, {(key, rule id): (x, y)}, for the current company; the nodes it does not name stay where they are."""
        placed = {(node.key or None, node.rule_id.id or None): node for node in self._liwan_layout()}
        added = []
        for owner, (x, y) in points.items():
            if owner in placed:
                placed[owner].write({'x': x, 'y': y})
            else:
                key, rule_id = owner
                added.append({'key': key, 'rule_id': rule_id, 'x': x, 'y': y})
        try:
            self.create(added)
        except UniqueViolation as error:
            # The other row was committed after this transaction's snapshot, so only Odoo's request retry can find it.
            message = 'the same board node was placed by a concurrent transaction; retry transaction'
            raise ConcurrencyError(message) from error
