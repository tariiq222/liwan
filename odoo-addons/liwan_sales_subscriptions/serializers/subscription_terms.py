# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_sales.serializers.order import STATE_WIRE
from odoo.addons.liwan_subscriptions.serializers.parsing import (
    parse_cycle_name,
    parse_date,
    parse_text,
    refuse_unknown,
    require,
)
from odoo.addons.liwan_subscriptions.serializers.subscription import day

TERMS_KEYS = ('cycle', 'founding_ends_on', 'admin_name', 'admin_login')


def parse_terms(payload):
    """The terms of a PUT, every one required but the chosen address, or a 422 ``invalid`` on the key."""
    refuse_unknown(payload, (*TERMS_KEYS, 'workspace_slug'))
    require(payload, *TERMS_KEYS)
    return {
        'cycle': parse_cycle_name(payload['cycle']),
        'founding_ends_on': parse_date(payload['founding_ends_on'], 'founding_ends_on'),
        **{key: parse_text(payload[key], key) for key in ('admin_name', 'admin_login')},
        'workspace_slug': parse_text(payload.get('workspace_slug'), 'workspace_slug', required=False),
    }


def _dump_terms(order):
    if not order.liwan_subscription_cycle:
        return None
    return {
        'cycle': order.liwan_subscription_cycle,
        'founding_ends_on': day(order.liwan_founding_ends_on),
        'admin_name': order.liwan_subscription_admin_name or None,
        'admin_login': order.liwan_subscription_admin_login or None,
        'workspace_slug': order.liwan_subscription_workspace_slug or None,
        'currency': order.currency_id.name,
        'lines': [{
            'product_id': line.product_id.product_tmpl_id.id, 'name': line.product_id.product_tmpl_id.name,
            'quantity': line.product_uom_qty, 'unit_price': line.liwan_subscription_price,
        } for line in order._liwan_subscription_lines()],
    }


def dump_order_subscription(order):
    """The subscription side of a quotation: its terms, why it could not open now, and the subscription it opened."""
    subscription = order.liwan_subscription_id
    return {
        'terms': _dump_terms(order),
        'problem': order._liwan_subscription_problem(),
        'subscription': {name: subscription[name] for name in ('id', 'reference', 'status')} if subscription else None,
    }


def dump_contract(order):
    """The order that opened a subscription, as its contract."""
    money = order.currency_id.round
    return {
        'order': {'id': order.id, 'number': order.name, 'state': STATE_WIRE[order.state]},
        'cycle': order.liwan_subscription_cycle,
        'founding_ends_on': day(order.liwan_founding_ends_on),
        'currency': order.currency_id.name,
        'amount_total': money(order.amount_total),
        'prepaid': money(order._liwan_received()),
        'answer': order.liwan_answer or None,
        'answered_at': iso(order.liwan_answered_on),
        'signed_by': order.signed_by or None,
        'signed_at': iso(order.signed_on),
        'signature_method': order.liwan_signature_method or None,
    }
