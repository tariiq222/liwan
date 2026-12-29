# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_subscriptions.models.subscription import STATUSES


def day(value):
    return fields.Date.to_string(value) if value else None


def _customer(partner):
    return {'id': partner.id, 'name': partner.name}


def _person(user):
    return {'id': user.id, 'name': user.name} if user else None


def cycle_amount(subscription):
    """What the lines cost for one cycle, tax exclusive, ignoring free days."""
    return subscription.currency_id.round(sum(line.quantity * line.unit_price for line in subscription.line_ids))


def dump_options(line):
    """The ``options`` key of a line, left out when no choice was made: the line is the whole application."""
    return {} if line.options is False else {'options': line.options}


def dump_limits(line):
    """The ``limits`` key of a line, left out when none was set: every limit is the application's own."""
    return {'limits': line.limits} if line.limits else {}


def dump_line(line):
    template = line.product_id.product_tmpl_id
    return {
        'id': line.id,
        'product_id': template.id,
        'product_code': line.product_id.default_code or None,
        'product_name': template.name,
        'quantity': line.quantity,
        'unit_price': line.unit_price,
        'free_until': day(line.free_until),
        **dump_options(line),
        **dump_limits(line),
        'usage_used': line.usage_used,
        'usage_limit': line.usage_limit,
    }


def dump_charge(charge):
    return {
        'id': charge.id,
        'sequence': charge.sequence,
        'period_start': day(charge.period_start),
        'period_end': day(charge.period_end),
        'due_on': day(charge.due_on),
        'invoice_id': charge.invoice_id or None,
        'invoiced_on': day(charge.invoiced_on),
        'settlement': charge.settlement or None,
        'settled_on': day(charge.settled_on),
        'refunded_on': day(charge.refunded_on),
        'lines': [
            {
                'product_code': line.product_id.default_code or None, 'quantity': line.quantity,
                'unit_price': line.unit_price,
            }
            for line in charge.line_ids
        ],
    }


def dump_settle_period(subscription):
    """The period a manual settlement would cover now; the request to settle names it."""
    period = subscription._liwan_offered_period()
    return {'period_start': day(period[0]), 'period_end': day(period[1])} if period else None


def dump_subscription_summary(subscription):
    today = subscription._liwan_today(subscription.company_id)
    return {
        'id': subscription.id,
        'reference': subscription.reference,
        'status': subscription.status,
        'cycle': subscription.cycle,
        'external_ref': subscription.external_ref or None,
        'customer': _customer(subscription.partner_id),
        'founding_ends_on': day(subscription.founding_ends_on),
        'renewal_date': day(subscription.renewal_date),
        'covered_until': day(subscription.covered_until),
        'renewal_stopped': subscription.renewal_stopped,
        'overdue': subscription._liwan_is_overdue(today),
        'currency': subscription.currency_id.name,
        'amount': cycle_amount(subscription),
        'revision': subscription.revision,
        'updated_at': iso(subscription.write_date),
    }


def dump_subscription(subscription):
    """The whole subscription: its summary, the administrator, the dates of the clocks, the lines, the charges, the period
    a manual settlement would cover and what a refund may do. Never a raw ``read()``."""
    refund = subscription._liwan_refund_allowed()
    return {
        **dump_subscription_summary(subscription),
        'today': day(subscription._liwan_today(subscription.company_id)),
        'seller': _person(subscription.user_id),
        'admin': {'name': subscription.admin_name, 'login': subscription.admin_login},
        'paid_until': day(subscription.paid_until),
        'anchor_date': day(subscription.anchor_date),
        'grace_ends_on': day(subscription.grace_ends_on),
        'suspension_ends_on': day(subscription.suspension_ends_on),
        'ended_on': day(subscription.ended_on),
        'delivery_state': subscription.delivery_state,
        'delivery_reason': subscription.delivery_reason or None,
        'workspace_url': subscription.workspace_url or None,
        'workspace_slug': subscription.workspace_slug or None,
        'usage_reported_at': iso(subscription.usage_reported_at),
        'delivery_failed_at': iso(subscription.delivery_failed_at),
        'refund_due_at': iso(subscription.refund_due_at),
        'lines': [dump_line(line) for line in subscription.line_ids],
        'charges': [dump_charge(charge) for charge in subscription.charge_ids],
        'settle_period': dump_settle_period(subscription),
        'refund': refund,
        'created_at': iso(subscription.create_date),
    }


def dump_subscriptions(subscriptions):
    return [dump_subscription_summary(subscription) for subscription in subscriptions]


def dump_log_row(row):
    return {
        'id': row.id,
        'kind': row.kind,
        'from_status': row.from_status or None,
        'to_status': row.to_status or None,
        'old_date': day(row.old_date),
        'new_date': day(row.new_date),
        'detail': row.detail or None,
        'trigger': row.trigger,
        'reason': row.reason or None,
        'user': _person(row.user_id),
        'at': iso(row.at),
        'charge_id': row.charge_id.id or None,
        'revision_after': row.revision_after,
    }


def parse_filters(args):
    """The search domain of the list's query arguments: ``status``, ``customer_id``, ``seller_id`` and ``q``."""
    domain = []
    status = args.get('status')
    if status is not None:
        if status not in STATUSES:
            raise ApiError(422, 'invalid', f'status must be one of {STATUSES}', field='status')
        domain.append(('status', '=', status))
    for param, field in (('customer_id', 'partner_id'), ('seller_id', 'user_id')):
        raw = args.get(param)
        if raw is not None:
            if not raw.isdecimal() or int(raw) < 1:
                raise ApiError(422, 'invalid', f'{param} must be a positive integer', field=param)
            domain.append((field, '=', int(raw)))
    query = args.get('q')
    if query:
        domain += ['|', '|', ('reference', 'ilike', query), ('external_ref', 'ilike', query), ('partner_id.name', 'ilike', query)]
    return domain
