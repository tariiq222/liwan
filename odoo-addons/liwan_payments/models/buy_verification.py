# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Purpose-bound purchase email proof; this never signs a buyer into an account."""
import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import NamedTuple
from uuid import UUID, uuid4

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, LockError, ValidationError
from odoo.tools import email_normalize, email_split

from odoo.addons.liwan_core.models import mail_layout
from odoo.addons.liwan_core.models.login_code import normalize_code

CODE_TTL = timedelta(minutes=5)
PROOF_TTL = timedelta(minutes=15)
COOLDOWN = timedelta(seconds=60)
MAX_ATTEMPTS = 5
ADDRESS_HOURLY_SENDS = 5
ADDRESS_DAILY_SENDS = 10
LINK_HOURLY_SENDS = 100
COMPANY_DAILY_SENDS = 500
# Quotas need a full day's sends even after their codes and proofs expire.
RETENTION = timedelta(days=1)


class BuyVerificationRefused(NamedTuple):
    """Returned, not raised: the controller must retain a failed attempt's writes."""
    status: int
    code: str
    message: str


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _code_digest(challenge_id, code):
    # A fresh UUID salts each short code; a database copy does not expose a plain or unsalted six-digit hash.
    return hashlib.pbkdf2_hmac('sha256', code.encode(), challenge_id.encode(), 100_000).hex()


class LiwanOSPaymentsBuyVerification(models.Model):
    _name = 'liwan.payments.buy.verification'
    _description = 'LiwanOS purchase email verification'
    _liwan_scope = 'company'
    _order = 'id desc'
    _rec_name = 'challenge_id'

    link_id = fields.Many2one('liwan.payments.buy.link', required=True, ondelete='cascade', index=True)
    partner_id = fields.Many2one('res.partner', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', required=True, ondelete='cascade', index=True)
    challenge_id = fields.Char(required=True, copy=False, index=True)
    email_digest = fields.Char(required=True, copy=False, index=True)
    code_digest = fields.Char(copy=False)
    buyer_token_digest = fields.Char(copy=False, index=True)
    issued_at = fields.Datetime(required=True, index=True)
    expires_at = fields.Datetime(required=True)
    proof_expires_at = fields.Datetime()
    verified_at = fields.Datetime()
    revoked_at = fields.Datetime()
    attempt_count = fields.Integer(default=0, required=True)

    _challenge_unique = models.Constraint('UNIQUE(challenge_id)', 'The purchase challenge must be unique.')
    _buyer_token_unique = models.Constraint('UNIQUE(buyer_token_digest)', 'The purchase proof must be unique.')

    @api.model
    def _liwan_guard_link(self, link):
        """Only the caller that already validated the opaque link may enter this private service."""
        link.ensure_one()
        if not self.env.su or not link.env.su or self.env.company != link.company_id:
            raise AccessError(self.env._('Purchase verification requires an authorized company-scoped link.'))
        link._liwan_require_active()
        entitlement = self.env['liwan.entitlement.service']
        entitlement.require('payments.enabled')
        entitlement.require('payments.buy_links')
        entitlement._liwan_require_external_comms()
        if not entitlement._liwan_may_act_outward():
            raise AccessError(self.env._('This workspace cannot send purchase verification.'))

    @api.model
    def _liwan_recipient(self, link, email):
        """One eligible commercial customer; the caller never supplies a partner identifier."""
        if not isinstance(email, str) or not email:
            return self.env['res.partner'].browse()
        if link.partner_id:
            partner = link.partner_id
        else:
            candidates = link._liwan_buyer_candidates(email)
            if len(candidates) != 1:
                return self.env['res.partner'].browse()
            partner = candidates
        if not partner.active or not link._liwan_buyer_eligible(partner):
            return self.env['res.partner'].browse()
        # Customer classification never makes a vendor support contact a buyer. Include archived accounts,
        # and recheck here so the challenge, proof consumption and deferred mail share this exclusion.
        access = self.env['liwan.access.service']
        if any(access._liwan_is_vendor_support(user) for user in partner.with_context(active_test=False).user_ids):
            return self.env['res.partner'].browse()
        if email_normalize(partner.email or '') != email:
            return self.env['res.partner'].browse()
        return partner

    @api.model
    def _liwan_challenge(self, link, email):
        self._liwan_guard_link(link)
        challenge_id = str(uuid4())
        response = {'challenge_id': challenge_id, 'resend_after': int(COOLDOWN.total_seconds())}
        normalized = email_normalize(email) if isinstance(email, str) and len(email) <= 320 else False
        if not normalized:
            return response
        partner = self._liwan_recipient(link, normalized)
        outbound = self.env['liwan.outbound.mail']
        if not partner or not outbound._liwan_sender():
            return response
        try:
            # Privacy erase locks and updates this commercial root. A stale REPEATABLE READ request must retry
            # rather than recreate sensitive proof after erasure; a busy row gets the same generic no-send answer.
            partner.lock_for_update(allow_referencing=True)
        except LockError:
            return response
        partner.invalidate_recordset()
        current = self._liwan_recipient(link, normalized)
        if not current or current != partner:
            return response
        partner = current
        # Reuse only the tenant's send fence, never its sign-in codes or login authority. The fence mutates its
        # row, so Odoo's REPEATABLE READ retries a stale competing request before it counts these new sends.
        self.env.ref('liwan_core.login_code_quota')._liwan_lock()
        now = fields.Datetime.now()
        email_digest = _digest(normalized)
        scope = [('company_id', '=', link.company_id.id)]
        address = [*scope, ('email_digest', '=', email_digest)]
        recent = self.search(address, limit=1)
        if recent and recent.issued_at + COOLDOWN > now:
            return response
        hourly = now - timedelta(hours=1)
        daily = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if (
            self.search_count([*address, ('issued_at', '>=', hourly)]) >= ADDRESS_HOURLY_SENDS
            or self.search_count([*address, ('issued_at', '>=', daily)]) >= ADDRESS_DAILY_SENDS
            or self.search_count([*scope, ('link_id', '=', link.id), ('issued_at', '>=', hourly)]) >= LINK_HOURLY_SENDS
            or self.search_count([*scope, ('issued_at', '>=', daily)]) >= COMPANY_DAILY_SENDS
        ):
            return response
        raw_code = ''.join(secrets.choice('0123456789') for _ in range(6))
        self.search([
            ('link_id', '=', link.id), ('company_id', '=', link.company_id.id), ('partner_id', '=', partner.id),
            ('verified_at', '=', False), ('revoked_at', '=', False),
        ]).write({'revoked_at': now, 'code_digest': False})
        record = self.create({
            'link_id': link.id, 'partner_id': partner.id, 'company_id': link.company_id.id,
            'challenge_id': challenge_id, 'email_digest': email_digest,
            'code_digest': _code_digest(challenge_id, raw_code), 'issued_at': now,
            'expires_at': min(now + CODE_TTL, link.expires_at),
        })
        # Only the validated stored main email is used. Display names and extra recipients never pass this point.
        self._liwan_send_code(record, email_split(partner.email)[0], raw_code)
        return response

    @api.model
    def _liwan_refused(self):
        return BuyVerificationRefused(422, 'invalid', self.env._('The verification code is invalid or has expired.'))

    @api.model
    def _liwan_verify(self, link, challenge_id, code):
        self._liwan_guard_link(link)
        if not isinstance(challenge_id, str) or len(challenge_id) != 36:
            return self._liwan_refused()
        try:
            UUID(challenge_id)
        except ValueError:
            return self._liwan_refused()
        record = self.search([
            ('link_id', '=', link.id), ('company_id', '=', link.company_id.id), ('challenge_id', '=', challenge_id),
        ], limit=1)
        if not record:
            return self._liwan_refused()
        try:
            record.lock_for_update()
        except LockError:
            return self._liwan_refused()
        record.invalidate_recordset()
        now = fields.Datetime.now()
        if record.revoked_at or record.verified_at or record.expires_at <= now or record.attempt_count >= MAX_ATTEMPTS:
            return self._liwan_refused()
        normalized_code = normalize_code(code)
        if not normalized_code or not hmac.compare_digest(record.code_digest or '', _code_digest(challenge_id, normalized_code)):
            attempts = record.attempt_count + 1
            values = {'attempt_count': attempts}
            if attempts >= MAX_ATTEMPTS:
                values.update(revoked_at=now, code_digest=False)
            record.write(values)
            return self._liwan_refused()
        partner = self._liwan_recipient(link, email_normalize(record.partner_id.email or ''))
        if partner != record.partner_id or _digest(email_normalize(partner.email or '') or '') != record.email_digest:
            record.write({'revoked_at': now, 'code_digest': False})
            return self._liwan_refused()
        raw_token = secrets.token_urlsafe(32)
        record.write({
            'verified_at': now, 'code_digest': False,
            'buyer_token_digest': _digest(raw_token), 'proof_expires_at': min(now + PROOF_TTL, link.expires_at),
        })
        return {'buyer_token': raw_token}

    @api.model
    def _liwan_proof(self, link, buyer_token):
        self._liwan_guard_link(link)
        refusal = self.env._('The buyer verification is invalid or has expired.')
        if not isinstance(buyer_token, str) or not 32 <= len(buyer_token) <= 128:
            raise ValidationError(refusal)
        digest = _digest(buyer_token)
        record = self.search([
            ('link_id', '=', link.id), ('company_id', '=', link.company_id.id), ('buyer_token_digest', '=', digest),
            ('verified_at', '!=', False), ('revoked_at', '=', False), ('proof_expires_at', '>', fields.Datetime.now()),
        ], limit=1)
        if not record or not hmac.compare_digest(record.buyer_token_digest, digest):
            raise ValidationError(refusal)
        normalized = email_normalize(record.partner_id.email or '')
        partner = self._liwan_recipient(link, normalized) if normalized else self.env['res.partner'].browse()
        if not partner or partner != record.partner_id or _digest(normalized) != record.email_digest:
            raise ValidationError(refusal)
        return record

    @api.model
    def _liwan_send_code(self, record, recipient, code):
        outbound = self.env['liwan.outbound.mail']
        sender = outbound._liwan_sender()
        base_url = outbound._liwan_base_url()
        company_id, record_id = record.company_id.id, record.id

        def build(env):
            service = env['liwan.payments.buy.verification'].with_context(allowed_company_ids=[company_id])
            service = service.with_company(env['res.company'].browse(company_id))
            current = service.browse(record_id).exists()
            if not current or current.revoked_at or current.verified_at or current.expires_at <= fields.Datetime.now():
                message = 'purchase verification is no longer deliverable'
                raise ValidationError(message)
            service._liwan_guard_link(current.link_id)
            partner = service._liwan_recipient(current.link_id, email_normalize(recipient))
            if partner != current.partner_id or _digest(email_normalize(partner.email or '') or '') != current.email_digest:
                message = 'purchase verification recipient is no longer eligible'
                raise ValidationError(message)
            return env['liwan.outbound.mail']._liwan_compose(
                sender, recipient, 'رمز التحقق من الشراء — ليوان', ('التحقق من الشراء', 'Purchase verification'),
                [
                    mail_layout.Heading('التحقق من بريد المشتري', 'Verify your purchase email'),
                    mail_layout.Text(f'رمز التحقق لإتمام الشراء: {code}', f'Your purchase verification code: {code}'),
                    mail_layout.Note(
                        'هذا الرمز مخصص للشراء فقط، وتنتهي صلاحيته خلال خمس دقائق. لا تشاركه مع أحد.',
                        'This code is for this purchase only and expires in five minutes. Do not share it.',
                    ),
                ], base_url,
            )

        # The shared account-mail path uses the cron/root identity too: a public link has no mail/verification ACL.
        # The build revalidates the scoped proof, recipient, lifecycle and outward policy before composing anything.
        outbound._liwan_send_after_commit('purchase verification mail', SUPERUSER_ID, build)

    @api.model
    def _liwan_purge(self):
        """Delete expired transient proof after its send no longer contributes to any daily quota."""
        now = fields.Datetime.now()
        self.search([
            ('issued_at', '<', now - RETENTION), ('expires_at', '<=', now),
            '|', ('proof_expires_at', '=', False), ('proof_expires_at', '<=', now),
        ], limit=1000).unlink()
