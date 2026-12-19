# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_purchase.serializers.orders import parse_revision

# ``PURCHASE_LIMITS.comment`` in packages/contracts/src/purchase/orders.ts.
MAX_COMMENT = 1_000
NUL = '\x00'


def parse_reject(payload):
    """``(revision, comment)`` of a rejection: the revision read and the reason, required and shown to the sender."""
    unknown = sorted(set(payload) - {'revision', 'comment'})
    if unknown:
        raise ApiError(422, 'invalid', f'field {unknown[0]!r} is not accepted', field=unknown[0])
    comment = payload.get('comment')
    if not isinstance(comment, str) or not comment.strip() or len(comment.strip()) > MAX_COMMENT or NUL in comment:
        raise ApiError(422, 'invalid', f'comment is required and at most {MAX_COMMENT} characters', field='comment')
    return parse_revision(payload), comment.strip()
