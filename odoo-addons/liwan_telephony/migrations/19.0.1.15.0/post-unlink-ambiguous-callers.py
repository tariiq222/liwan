# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """A call keeps its customer only when that customer is the one active customer of its number in its company.

    Calls used to be linked to the first contact with the number: an employee, a supplier or one of several customers
    who share it. Such a link is cleared and no new one is made. A call without a number is left alone.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    customers = env['liwan.customers.service']
    for number, company, calls in env['liwan.telephony.call']._read_group(
        [('remote_number', '!=', False), ('partner_id', '!=', False)], ['remote_number', 'company_id'], ['id:recordset'],
    ):
        customer = customers._liwan_single_match(number, company)
        calls.filtered_domain([('partner_id', 'not in', customer.ids)]).write({'partner_id': False})
