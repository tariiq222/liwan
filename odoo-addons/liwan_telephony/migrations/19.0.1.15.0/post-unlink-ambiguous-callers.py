# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_telephony.models.privacy_hooks import customers_with_numbers

_logger = logging.getLogger('odoo.addons.liwan_telephony.migrations')


def migrate(cr, version):
    """Clear the customer of a call only when that link is provably wrong.

    Calls used to be linked to the first contact with the number. A link is wrong when the contact is no customer, or
    when that customer and another one in the call's scope (no company or the call's company, archived included) both
    have the number today. A customer who no longer has the number had it when the call was linked, so that call stays
    theirs. A call without a number is left alone, and no new link is made.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Call = env['liwan.telephony.call']
    groups = Call._read_group(
        [('remote_number', '!=', False), ('partner_id', '!=', False)],
        ['remote_number', 'company_id', 'partner_id'], ['id:recordset'],
    )
    holders = customers_with_numbers(env, {number for number, *_rest in groups}).grouped('phone_sanitized')
    wrong = Call
    for number, company, partner, calls in groups:
        customers = holders.get(number, partner.browse()).filtered_domain([('company_id', 'in', [False, company.id])])
        if not partner.liwan_party or (partner in customers and customers - partner):
            wrong |= calls
    wrong.write({'partner_id': False})
    _logger.info('liwan_telephony: %d wrong customer links of calls cleared: %s', len(wrong), sorted(wrong.ids))
