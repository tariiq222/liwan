# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import iso


def dump_sales_request(row):
    return {
        'id': row.id, 'request_id': row.request_id, 'kind': row.kind, 'state': row.state,
        'registration_name': row.registration_name, 'registration_email': row.registration_email or '',
        'registration_phone': row.registration_phone or '', 'registration_company': row.registration_company or '',
        'company': row.request_company or None, 'activity': row.activity or None, 'contact': row.contact or None,
        'contact_name': row.contact_name or None, 'contact_mobile': row.contact_mobile or None,
        'created_at': iso(row.create_date),
    }
