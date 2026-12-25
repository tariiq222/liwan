# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Who a meeting tells: its bells and its invitation mails go to the customer's people, never to vendor support."""


def without_vendor_support(partners):
    service = partners.env['liwan.access.service']
    return partners.filtered(lambda partner: not any(
        service._liwan_is_vendor_support(user) for user in partner.with_context(active_test=False).user_ids
    ))
