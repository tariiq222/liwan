# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The ``SubscriptionSnapshot`` of the integration contract (spec section 7, ``packages/contracts/src/subscriptions``).

One builder for the three outbound events and the pull route: every key is always present and a missing value is ``null``,
but ``workspace_slug``, which is left out when no address was chosen, the ``options`` of a line without a choice of modules, and
the ``limits`` of a line without any.
"""
from .subscription import day, dump_limits, dump_options
from odoo.addons.liwan_api.serializers.common import iso


def _text(value):
    return value or None


def dump_address(partner):
    """The postal address of the customer, or None when it has none."""
    address = {
        'street': _text(partner.street), 'city': _text(partner.city), 'postal_code': _text(partner.zip),
        'country_code': _text(partner.country_id.code),
    }
    return address if any(address.values()) else None


def dump_company_profile(partner, logo_url):
    """What the customer's company says about itself; ``liwan_legal_name`` is read where the field exists."""
    return {
        'name': partner.name,
        'legal_name': _text(partner.liwan_legal_name) if 'liwan_legal_name' in partner._fields else None,
        'tax_number': _text(partner.vat),
        'commercial_registration': _text(partner.company_registry),
        'address': dump_address(partner),
        'phone': _text(partner.phone),
        'email': _text(partner.email),
        'logo_url': logo_url,
    }


def dump_snapshot(subscription):
    """The snapshot of ``subscription`` as it is now, with its current ``revision`` and ``updated_at`` (the moment of the
    last revision bump)."""
    partner = subscription.partner_id
    return {
        'id': subscription.id,
        'revision': subscription.revision,
        'external_ref': _text(subscription.external_ref),
        'customer': {'id': partner.id, 'external_ref': _text(partner.ref)},
        'company_profile': dump_company_profile(partner, subscription._liwan_logo_url()),
        'admin': {'name': subscription.admin_name, 'login': subscription.admin_login},
        **({'workspace_slug': subscription.workspace_slug} if subscription.workspace_slug else {}),
        'lines': [
            {
                'product_code': line.product_id.default_code, 'quantity': line.quantity, 'free_until': day(line.free_until),
                **dump_options(line), **dump_limits(line),
            }
            for line in subscription.line_ids.sorted('id')
        ],
        'cycle': subscription.cycle,
        'status': subscription.status,
        'founding_ends_on': day(subscription.founding_ends_on),
        'renewal_date': day(subscription.renewal_date),
        'covered_until': day(subscription.covered_until),
        'delivery_state': subscription.delivery_state,
        'customer_portal_url': subscription._liwan_customer_portal_url(),
        'updated_at': iso(subscription.revised_at),
    }
