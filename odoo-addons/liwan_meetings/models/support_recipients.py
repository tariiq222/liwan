# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Who a meeting tells: its bells and its invitation mails go to the customer's people, never to vendor support."""


def without_vendor_support(partners):
    """PARTNERS less the contacts of vendor support.

    The team account is homed in the root, so an administrator of a branch reads its contact as one without a user: its
    contact is known by its own id.
    """
    service = partners.env['liwan.access.service']
    _account_id, contact_id = partners.env['liwan.tenant.profile']._liwan_support_account_ids()
    return partners.filtered(lambda partner: partner.id != contact_id and not any(
        service._liwan_is_vendor_support(user) for user in partner.with_context(active_test=False).user_ids
    ))
