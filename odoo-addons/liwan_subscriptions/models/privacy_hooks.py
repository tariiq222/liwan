# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from . import gate, revision_hold
from odoo.addons.liwan_customers.models.privacy_hooks import (
    ACTION_RETAIN,
    refuse_incomplete,
)

OWNER = 'liwan_subscriptions'
KEY = 'subscriptions'
EXPORT_HEADER = (
    'id', 'reference', 'customer_id', 'status', 'cycle', 'external_ref', 'admin_name', 'admin_login', 'workspace_slug',
    'founding_ends_on', 'paid_until', 'ended_on', 'created',
)


def subscription_domain(partners):
    return [('partner_id', 'in', partners.ids)]


class LiwanSubscriptionsPrivacyHooks(models.AbstractModel):
    """What Subscriptions holds about a customer: its subscriptions, with the administrator's name and login and the chosen address.

    An erase is refused (409 ``erase_incomplete``) while a customer has a live subscription, and for the ended ones it
    clears those three and keeps the record, its charges and its log: they are billing records.
    """
    _inherit = 'liwan.customers.privacy.hooks'

    @api.model
    def _liwan_subject_coverage(self):
        return {**super()._liwan_subject_coverage(), KEY: ('liwan.subscription', subscription_domain)}

    @api.model
    def _liwan_subscriptions_of(self, partners):
        """The subscriptions of the parties, ended ones included, as the caller reaches them; none for a caller with no
        read ACL on them (the service then finds a difference and says ``complete: false``). The ACL and not
        ``subscriptions.read``: the billing group reads without that capability, and a session also reads the companies
        where the caller holds it, so rows the service counts as reached must be exported and erased here."""
        subscriptions = self.env['liwan.subscription']
        if not subscriptions.has_access('read'):
            return subscriptions
        return subscriptions.with_context(active_test=False).search(subscription_domain(partners))

    @api.model
    def _liwan_subject_export(self, partners):
        return [
            *super()._liwan_subject_export(partners),
            {
                'key': KEY, 'title': 'Subscriptions', 'header': list(EXPORT_HEADER),
                'rows': [
                    [
                        subscription.id, subscription.reference, subscription.partner_id.id, subscription.status,
                        subscription.cycle, subscription.external_ref or None, subscription.admin_name,
                        subscription.admin_login, subscription.workspace_slug or None, subscription.founding_ends_on, subscription.paid_until or None,
                        subscription.ended_on or None, subscription.create_date,
                    ]
                    for subscription in self._liwan_subscriptions_of(partners)
                ],
            },
        ]

    @api.model
    def _liwan_subject_erase_preview(self, partners):
        return [
            *super()._liwan_subject_erase_preview(partners),
            {'key': KEY, 'owner': OWNER, 'action': ACTION_RETAIN, 'count': len(self._liwan_subscriptions_of(partners))},
        ]

    @api.model
    def _liwan_subject_erase(self, partners):
        subscriptions = self._liwan_subscriptions_of(partners)
        if subscriptions.filtered(lambda subscription: subscription.status != 'ended'):
            refuse_incomplete([{'key': KEY, 'owner': OWNER, 'reason': 'live_subscription'}])
        if subscriptions and not subscriptions.has_access('write'):
            refuse_incomplete([{'key': KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}])
        # The customer is anonymised in several writes and the administrator last: no event may carry what is half erased.
        with revision_hold.held(self.env):
            counts = super()._liwan_subject_erase(partners)
            with gate.opened('liwan.subscription', subscriptions.ids):
                for subscription in subscriptions:
                    subscription.write({
                        'admin_name': f'Erased {subscription.id}', 'admin_login': f'erased-{subscription.id}', 'workspace_slug': False,
                    })
        counts[KEY] = len(subscriptions)
        return counts


class LiwanSubscriptionsPrivacyService(models.AbstractModel):
    _inherit = 'liwan.customers.privacy.service'

    @api.model
    def _liwan_erase(self, customer_id, token, confirmation, reason, received_on=None):
        """The hold around the whole erase, so it also covers what a hook outside this application's writes to the
        customer, whatever its place in the chain of hooks."""
        with revision_hold.held(self.env):
            return super()._liwan_erase(customer_id, token, confirmation, reason, received_on=received_on)
