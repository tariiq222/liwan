# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What a claim and a custody booking share: the capability test, the accounting block and the guards on a payment."""
from odoo.addons.liwan_api.controllers.common import ApiError

PAYMENT_JOURNAL_TYPES = ('bank', 'cash')
VIEW_KEYS = ('entry_id', 'entry_name', 'payment_id', 'payment_name')


def can(env, key, company):
    """The caller holds the finance capability ``key`` in ``company`` while the finance application is on."""
    return (env['liwan.entitlement.service']._liwan_feature_write('finance.enabled')
            and env['liwan.access.service']._liwan_has_capability(env.user, key, company=company))


def finance_view(source, entry, payment, draft):
    """The accounting block of ``source``: its posted ``entry`` and ``payment`` (names only for a reader of them), or the
    ``draft`` ids waiting for finance; None while it has neither."""
    if not (entry or payment or draft):
        return None
    env, company = source.env, source.company_id
    return {
        **dict.fromkeys(VIEW_KEYS), **draft,
        'entry_id': entry.id or None, 'entry_name': entry.name if entry and can(env, 'finance.entries.read', company) else None,
        'payment_id': payment.id or None, 'payment_name': payment.name if payment and can(env, 'finance.payments.read', company) else None,
    }


def require_payment_journal(journal, company):
    """The journal pays or receives in the company currency, from a bank or a cash book of the company."""
    if journal.company_id != company or journal.type not in PAYMENT_JOURNAL_TYPES:
        raise ApiError(422, 'invalid', 'the journal must be a bank or cash journal', field='journal_id')
    if journal.currency_id and journal.currency_id != company.currency_id:
        raise ApiError(422, 'invalid', 'the journal must be in the company currency', field='journal_id')


def payment_values(employee, amount, memo, account, *, outbound):
    """The payment of ``amount`` between the company and ``employee`` against ``account``."""
    return {
        'payment_type': 'outbound' if outbound else 'inbound', 'partner_type': 'supplier',
        'partner_id': employee.work_contact_id.id, 'amount': amount, 'memo': memo, 'destination_account_id': account.id,
    }
