# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import MissingError
from odoo.fields import Command

# No I, L, O, 0 or 1: a person reads the code off one screen and types it on another.
CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
CODE_LENGTH = 6
PAIRING_MINUTES = 10
MAX_PENDING = 50
# Set only around the write that a device was seen, which a read-only branch or tenant keeps; a request cannot forge it.
SEEN_CONTEXT = 'liwan_queue.device_seen'
SEEN_TOKEN = object()


class LiwanQueueDevice(models.Model):
    """A browser that serves one branch as a kiosk or a display, with its own token and no user session.

    It starts as a pending pairing, with a code and no company. A manager binds the code to the branch, then the device
    claims its token (``liwan.queue.guest``). Token and pairing secret are stored only as hashes; deleting the row
    revokes the device.
    """

    _name = 'liwan.queue.device'
    _description = 'LiwanOS queue device'
    _liwan_scope = 'company'
    _order = 'name, id'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', index=True, ondelete='cascade', help='Empty while the pairing is pending.')
    name = fields.Char()
    kind = fields.Selection([('display', 'Display'), ('kiosk', 'Kiosk')])
    queue_ids = fields.Many2many('liwan.queue.queue', string='Services', check_company=True)
    token_hash = fields.Char(copy=False)
    pairing_code = fields.Char(copy=False)
    pairing_secret_hash = fields.Char(copy=False)
    pairing_expires_at = fields.Datetime(copy=False)
    paired_at = fields.Datetime(copy=False)
    last_seen_at = fields.Datetime(copy=False)
    # Not a boolean, which cannot tell a display that said no from one that has not said.
    voice_available = fields.Selection([('yes', 'Yes'), ('no', 'No')], copy=False, help='Empty until the display reports it.')

    _pairing_code_unique = models.UniqueIndex(
        '(pairing_code) WHERE pairing_code IS NOT NULL', 'a pairing code belongs to one device',
    )
    _bound_whole = models.Constraint(
        'CHECK(num_nulls(company_id, name, kind, paired_at) IN (0, 4))',
        'a device is pending, or bound with a branch, a name, a kind and a pairing time',
    )

    @api.model
    def _liwan_bind(self, code, kind, name, queues):
        """Give the pending device showing CODE to the current company; an unknown or expired code is not found.

        The device then has a whole pairing window to claim its token, however late the code was typed.
        """
        now = fields.Datetime.now()
        device = self.search([
            ('pairing_code', '=', ''.join(code.split()).upper()),
            ('company_id', '=', False),
            ('pairing_expires_at', '>', now),
        ])
        if not device:
            raise MissingError(self.env._('Record does not exist'))
        device.write({
            'company_id': self.env.company.id,
            'name': name,
            'kind': kind,
            'queue_ids': [Command.set(queues.ids)],
            'paired_at': now,
            'pairing_expires_at': self._liwan_pairing_expiry(now),
        })
        return device

    @api.model
    def _liwan_pairing_expiry(self, now):
        return now + timedelta(minutes=PAIRING_MINUTES)
