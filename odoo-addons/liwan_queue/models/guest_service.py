# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib
import secrets

from odoo import api, fields, models
from odoo.exceptions import MissingError
from odoo.tools import consteq

from .queue_device import CODE_ALPHABET, CODE_LENGTH, MAX_PENDING

TOKEN_BYTES = 32
MAX_TOKEN_LENGTH = 128
# The widest id a PostgreSQL ``integer`` column holds: a larger one names no record.
MAX_RECORD_ID = 2 ** 31 - 1
# Compared when there is no stored hash, so that case takes the same time. No text is known to hash to it.
NO_HASH = '0' * 64


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


class LiwanQueueGuest(models.AbstractModel):
    """What a device or a visitor may reach with its own token and no account.

    Every refusal is the same not-found, whatever its cause. A record comes back elevated and pinned to its company, so
    what a public route reads and writes through it needs no further elevation; the routes decide what is shown.
    """

    _name = 'liwan.queue.guest'
    _description = 'LiwanOS queue guest service'
    _liwan_scope = 'global'

    @api.model
    def _liwan_elevated(self, model_name):
        """The one elevation of this addon: the public user holds no ACL on any queue model.

        Only the methods below call it, each to check a secret before it answers a record or to keep the pairings.
        """
        return self.env[model_name].sudo()

    # ---- pairing ----

    @api.model
    def _liwan_new_pairing(self):
        """``(device, code, secret)`` of a new pending device. Expired ones are dropped, and past ``MAX_PENDING`` the oldest.

        Refusing at the cap would let an anonymous caller close pairing to everyone. A device a manager bound is not
        pending, whether or not it has claimed its token, so no caller can push it out.
        """
        Device = self._liwan_elevated('liwan.queue.device')
        now = fields.Datetime.now()
        pending = Device.search([('company_id', '=', False)], order='id')
        waiting = pending.filtered(lambda device: device.pairing_expires_at > now)
        evicted = waiting[:max(0, len(waiting) - MAX_PENDING + 1)]
        (pending - waiting + evicted).unlink()
        code, secret = self._liwan_free_code(Device), secrets.token_urlsafe(TOKEN_BYTES)
        device = Device.create({
            'pairing_code': code,
            'pairing_secret_hash': hash_token(secret),
            'pairing_expires_at': Device._liwan_pairing_expiry(now),
        })
        return device, code, secret

    @api.model
    def _liwan_free_code(self, devices):
        while True:
            code = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            if not devices.search_count([('pairing_code', '=', code)], limit=1):
                return code

    @api.model
    def _liwan_pending(self, device_id, secret):
        """The device that keeps SECRET and has not claimed its token: bound once it has a company."""
        device = self._liwan_row('liwan.queue.device', 'id', device_id)
        self._liwan_check_secret(device.pairing_secret_hash, secret)
        if device.pairing_expires_at <= fields.Datetime.now():
            raise self._liwan_missing()
        return self._liwan_pinned(device) if device.company_id else device

    @api.model
    def _liwan_claim_token(self, device):
        """The long token of DEVICE, from ``_liwan_pending`` and bound. It is answered here once and ends the pairing."""
        token = secrets.token_urlsafe(TOKEN_BYTES)
        device.write({
            'token_hash': hash_token(token),
            'pairing_code': False,
            'pairing_secret_hash': False,
            'pairing_expires_at': False,
        })
        return token

    # ---- the holders of a token ----

    @api.model
    def _liwan_device(self, device_id, token, kind):
        """The paired device of KIND whose token is TOKEN."""
        device = self._liwan_row('liwan.queue.device', 'id', device_id)
        self._liwan_check_secret(device.token_hash, token)
        if device.kind != kind:
            raise self._liwan_missing()
        return self._liwan_pinned(device)

    @api.model
    def _liwan_ticket(self, ticket_id, token):
        """The ticket whose access token is TOKEN, until its branch day ends."""
        ticket = self._liwan_row('liwan.queue.ticket', 'id', ticket_id)
        self._liwan_check_secret(ticket.access_token and hash_token(ticket.access_token), token)
        ticket = self._liwan_pinned(ticket)
        if ticket.day != ticket.env['liwan.queue.settings']._liwan_today(ticket.company_id):
            raise self._liwan_missing()
        return ticket

    @api.model
    def _liwan_branch(self, company_id, token):
        """The settings of the branch whose entry token is TOKEN, while it issues tickets to phones."""
        settings = self._liwan_row('liwan.queue.settings', 'company_id', company_id)
        self._liwan_check_secret(settings.public_token and hash_token(settings.public_token), token)
        if not settings.mobile_issuing:
            raise self._liwan_missing()
        return self._liwan_pinned(settings)

    # ---- checks ----

    @api.model
    def _liwan_row(self, model_name, field, value):
        """The elevated row whose FIELD is the id VALUE; empty for anything that is no id. No secret is checked yet."""
        valid = type(value) is int and 0 < value <= MAX_RECORD_ID
        return self._liwan_elevated(model_name).search([(field, 'in', [value] if valid else [])])

    @api.model
    def _liwan_check_secret(self, stored_hash, supplied):
        """Refuse unless SUPPLIED hashes to STORED_HASH, compared in constant time, also when there is no stored hash.

        The answer time then does not tell a missing record from a wrong secret.
        """
        # ``isascii``: every token is, and a lone surrogate cannot be encoded.
        usable = isinstance(supplied, str) and len(supplied) <= MAX_TOKEN_LENGTH and supplied.isascii()
        matches = consteq(stored_hash or NO_HASH, hash_token(supplied if usable else ''))
        if not (stored_hash and usable and matches):
            raise self._liwan_missing()

    @api.model
    def _liwan_pinned(self, record):
        """RECORD in its own company, which must be an active one of this tenant: an archived branch serves nobody."""
        if not (record.company_id.active and self._liwan_in_tenant(record.company_id)):
            raise self._liwan_missing()
        return record.with_company(record.company_id)

    @api.model
    def _liwan_in_tenant(self, company):
        """Whether COMPANY is the root company of the tenant profile or one of its branches.

        Tenant isolation is database-per-tenant, so a company outside that tree is another tenant's row, and its queue is
        never served here.
        """
        if not company:
            return False
        return company.root_id == self.env['liwan.entitlement.service']._liwan_profile().root_company_id

    @api.model
    def _liwan_missing(self):
        return MissingError(self.env._('Record does not exist'))
