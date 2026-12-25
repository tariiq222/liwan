# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api, fields

from odoo.addons.liwan_telephony.models.telephony_extension import DEFAULT_AGENT_STATUS
from odoo.addons.liwan_telephony.models.telephony_routing import DEFAULTS

RESYNC_CRON = 'liwan_telephony.ir_cron_liwan_telephony_queue_resync'


def migrate(cr, version):
    """Vendor support answers no phone: no extension and no call names it any more.

    Its extensions, archived ones too, stay as phones without a person, with their queue memberships, offline and with
    the default routing. A past call keeps its extension and its number.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    support = env['liwan.access.service']._liwan_vendor_support_users()
    env['liwan.telephony.call'].search([('user_id', 'in', support.ids)]).write({'user_id': False})
    extensions = env['liwan.telephony.extension'].search([('user_id', 'in', support.ids)])
    if not extensions:
        return
    # An ORM write of the person hands a phone with a saved routing over by asking pbx-agent at once, and fails without
    # its answer. An upgrade must not depend on the phone system, so the column is written alone and the scheduled
    # resynchronisation, asked for below, sends the new state as soon as the scheduler is back.
    env.flush_all()
    cr.execute('UPDATE liwan_telephony_extension SET user_id = NULL WHERE id = ANY(%s)', [extensions.ids])
    env.invalidate_all()
    extensions.write({
        'agent_status': DEFAULT_AGENT_STATUS, 'break_reason_id': False, 'agent_auto_reason': False,
        'agent_status_changed_at': fields.Datetime.now(),
    })
    for extension in extensions.filtered(lambda row: int(row.routing_revision)):
        extension._liwan_write_routing(DEFAULTS, after_commit=False)
    env.ref(RESYNC_CRON)._trigger()
