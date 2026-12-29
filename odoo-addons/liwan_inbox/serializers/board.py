# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Wire shape of the auto-reply board layout (packages/contracts/src/inbox/board.ts)."""


def dump_board_node(node):
    return {'key': node.key or None, 'rule_id': node.rule_id.id or None, 'x': node.x, 'y': node.y}
