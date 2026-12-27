# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Notices of a subscription: the seller's bell and the customer's mail, each sent once.

``liwan.subscription.notice`` is the sent log; its unique key (subscription, kind, reference day, step, audience) is what
makes a notice idempotent, whoever runs the timers twice. The customer is mailed only while the tenant may act outward,
the setting is on and the customer has a deliverable address.

The same setting covers the paid invoice, which a billing bridge mails: this module says for which charges
(``_liwan_charges_to_mail``) and tells the seller of one that did not reach the customer (``_liwan_tell_not_mailed``).
"""
import logging
from datetime import timedelta

from markupsafe import Markup, escape
from psycopg2 import IntegrityError

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import split_every

from . import gate
from .access_service import MANAGE
from .gated import GatedMixin
from .notification_types import KIND
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_mail import MAX_RECIPIENTS
from odoo.addons.liwan_notify.models.mail_send import deliverable_email

_logger = logging.getLogger(__name__)

MAIL_KIND = 'subscriptions.notice'
AUDIENCES = ('customer', 'seller', 'team')
# What the customer is told, as ``{kind: (Arabic, English)}``; the text names the reference and one date.
CUSTOMER_TEXTS = {
    'founding_ending': (
        'تنتهي الفترة التأسيسية لاشتراككم %(reference)s قريبًا وتبدأ فوترته في %(date)s.',
        'The founding period of your subscription %(reference)s is ending. Billing starts on %(date)s.',
    ),
    'payment_overdue': (
        'لم نستلم دفعة اشتراككم %(reference)s. نرجو السداد قبل %(date)s لتجنب إيقاف الخدمة.',
        'We have not received the payment for your subscription %(reference)s. Please pay before %(date)s to avoid suspension.',
    ),
    'suspended': (
        'أُوقف اشتراككم %(reference)s مؤقتًا لعدم السداد. يمكنكم إعادة تفعيله بالسداد قبل %(date)s وإلا انتهى.',
        'Your subscription %(reference)s is suspended for non-payment. Pay before %(date)s to restore it, or it will end.',
    ),
    'suspension_ending': (
        'ينتهي اشتراككم الموقوف %(reference)s في %(date)s ما لم يتم السداد.',
        'Your suspended subscription %(reference)s ends on %(date)s unless it is paid.',
    ),
    'ended': (
        'انتهى اشتراككم %(reference)s بتاريخ %(date)s.',
        'Your subscription %(reference)s ended on %(date)s.',
    ),
}
SUBJECTS = {
    'founding_ending': 'نهاية الفترة التأسيسية / Founding period ending',
    'payment_overdue': 'تذكير بالسداد / Payment reminder',
    'suspended': 'إيقاف الاشتراك / Subscription suspended',
    'suspension_ending': 'قرب انتهاء الاشتراك / Subscription about to end',
    'ended': 'انتهاء الاشتراك / Subscription ended',
}
# What the team is told about a delivery that failed, money to give back or an automatic charge whose outcome is not known, as
# ``{kind: (Arabic, English)}``; the text names the reference and one date.
TEAM_TEXTS = {
    'delivery_failed': (
        'تعذر تسليم مساحة العمل للاشتراك %(reference)s. تبقى الصفقة 72 ساعة قبل أن يستحق الاسترداد.',
        'The workspace of subscription %(reference)s could not be delivered. The deal is kept 72 hours before a refund is due.',
    ),
    'refund_due': (
        'مضت 72 ساعة على فشل تسليم الاشتراك %(reference)s، ويستحق استرداد ما دُفع.',
        'Delivery of subscription %(reference)s has failed for 72 hours: the payment is due for refund.',
    ),
    'delivery_unpaid': (
        'مضت 72 ساعة على فشل تسليم الاشتراك %(reference)s ولا دفعة لاستردادها.',
        'Delivery of subscription %(reference)s has failed for 72 hours and no payment is left to refund.',
    ),
    'payment_on_ended': (
        'انتهى الاشتراك %(reference)s ولديه دفعة يستحق استردادها.',
        'Subscription %(reference)s has ended and holds a payment that is due for refund.',
    ),
    'charge_unknown': (
        'نتيجة الخصم التلقائي لتجديد الاشتراك %(reference)s المستحق في %(date)s غير مؤكدة، وهي قيد التحقق. راجعوا بوابة الدفع والفاتورة قبل أي خصم جديد.',
        'The result of the automatic charge for the renewal of subscription %(reference)s due on %(date)s is not confirmed and is being checked. Check the payment gateway and the invoice before anyone charges again.',
    ),
}
TEAM_SUBJECTS = {
    'delivery_failed': 'فشل تسليم مساحة العمل / Workspace delivery failed',
    'refund_due': 'استرداد مستحق / Refund due',
    'delivery_unpaid': 'فشل التسليم ولا دفعة لاستردادها / Delivery failed, no payment to refund',
    'payment_on_ended': 'اشتراك منتهٍ ودفعة يستحق استردادها / Ended subscription, payment due for refund',
    'charge_unknown': 'خصم تلقائي قيد التحقق / Automatic charge being checked',
}
# What the seller's bell can say: the customer's kinds plus the events only the seller needs.
SELLER_EVENTS = (
    *CUSTOMER_TEXTS, *TEAM_TEXTS, 'activated', 'await_invoice', 'period_mismatch', 'void_after_settlement', 'unknown_payment', 'double_payment',
    'refund_ignored', 'refund_old_period', 'charge_failed', 'owed_invoice_paid', 'invoice_not_mailed',
)
# How many days after its settlement a paid invoice may still be mailed to the customer.
PAID_INVOICE_MAIL_DAYS = 30
# What the seller hears of a payment that needs a person: whether the customer gets its invoice is then left to them.
LEFT_TO_STAFF = ('double_payment', 'period_mismatch', 'owed_invoice_paid')


class LiwanSubscriptionNotice(GatedMixin, models.Model):
    """One notice sent for a subscription to one audience."""
    _name = 'liwan.subscription.notice'
    _description = 'LiwanOS subscription notice'
    _liwan_scope = 'company'
    _order = 'id'

    subscription_id = fields.Many2one('liwan.subscription', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='subscription_id.company_id', store=True, index=True)
    kind = fields.Selection([(kind, kind) for kind in SELLER_EVENTS], required=True)
    reference_date = fields.Date(required=True)
    step = fields.Integer(required=True, default=0)
    audience = fields.Selection([(audience, audience) for audience in AUDIENCES], required=True)
    sent_at = fields.Datetime(required=True, default=fields.Datetime.now)
    mail_id = fields.Many2one('mail.mail', ondelete='set null')

    _once = models.Constraint(
        'UNIQUE(subscription_id, kind, reference_date, step, audience)', 'a notice is sent once for its day and step',
    )


class LiwanSubscriptionNotices(models.Model):
    _inherit = 'liwan.subscription'

    def _liwan_notify(self, kind, reference_date, step=0, customer=None, seller=True):
        """Tell the seller (a bell) and, for a customer kind, the customer (a mail) about ``kind``, each once for the
        ``reference_date`` and ``step``; True when the seller's notice was new. Safe to call again."""
        self.ensure_one()
        if customer is None:
            customer = kind in CUSTOMER_TEXTS
        new = self._liwan_notify_seller(kind, reference_date, step) if seller else False
        if customer:
            self._liwan_notify_customer(kind, reference_date, step)
        return new

    def _liwan_alert(self, kind, reference_date, step=0, detail=None):
        """Tell the seller about something wrong that the system found (never the customer), and write it once in the
        log: a payment that cannot be placed, an automatic charge that failed, a void after a settlement, a refund of an
        unpaid invoice, an invoice that is not coming, a paid one that did not reach the customer."""
        self.ensure_one()
        if self._liwan_notify(kind, reference_date, step, customer=False):
            self._liwan_log('alert', 'system', detail=detail or kind)

    @api.model
    def _liwan_charges_to_mail(self):
        """The charges whose own invoice the customer is to get by mail now that it is paid: paid in the last
        ``PAID_INVOICE_MAIL_DAYS`` days, not on an ended subscription, not refunded, and not one of ``LEFT_TO_STAFF`` (their
        notice carries the charge as its step). None while the customer notices are off."""
        Charge = self.env['liwan.subscription.charge']
        if not self.env['liwan.subscriptions.settings']._liwan_current().customer_notices_enabled:
            return Charge
        charges = Charge.search([
            ('settlement', '=', 'paid'), ('settled_on', '>=', self._liwan_today() - timedelta(days=PAID_INVOICE_MAIL_DAYS)),
            ('invoice_id', '!=', False), ('paid_on_ended', '=', False), ('refunded_on', '=', False),
        ])
        told = self.env['liwan.subscription.notice'].search([
            ('kind', 'in', LEFT_TO_STAFF), ('step', 'in', charges.ids), ('audience', '=', 'seller'),
        ])
        return charges - charges.browse(told.mapped('step'))

    def _liwan_tell_not_mailed(self, charge):
        """Tell the seller, once, that the paid invoice of ``charge`` did not reach the customer. A failure here is logged and
        undone alone: the mails queued in the same transaction stay."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                self._liwan_alert(
                    'invoice_not_mailed', charge.due_on, charge.id, f'invoice {charge.invoice_id} did not reach the customer by mail',
                )
        except Exception:
            _logger.exception('subscription %s: the seller was not told of an invoice that was not mailed', self.id)

    def _liwan_team(self):
        """Who is told when a delivery fails, money is to be given back or a charge has no known outcome: the seller and every
        active internal member of the company who holds ``subscriptions.manage`` (the holders of the write capability)."""
        self.ensure_one()
        holders = self.env['liwan.access.service']._liwan_users_with_capability(self.company_id, MANAGE)
        return (self.user_id | holders).filtered('active')

    def _liwan_notify_team(self, kind, reference_date, step=0):
        """Tell the team (a bell each, and one mail to their addresses) about ``kind`` (one of ``TEAM_TEXTS``), once for the
        ``reference_date`` and ``step`` (the sent log decides); True when the notice was new."""
        self.ensure_one()
        with self.env.cr.savepoint():
            if not self._liwan_claim_notice(kind, reference_date, step, 'team'):
                return False
            users = self._liwan_team()
            for user in users:
                self.env['liwan.notify.service']._liwan_deliver(
                    self._name, self.id, KIND, user.partner_id, self.reference,
                    key=f'{KIND}:{self.id}:{kind}:{reference_date}:{step}:team:{user.id}',
                    values={'liwan_subscriptions_event': kind, 'liwan_subscriptions_reference': self.reference},
                )
            self._liwan_mail_team(kind, reference_date, users)
            return True

    def _liwan_mail_team(self, kind, reference_date, users):
        """One mail of ``kind`` to the addresses of ``users`` that can be delivered, while the tenant may act outward; a larger team
        gets one for every ``MAX_RECIPIENTS`` addresses. It is sent while a payment is recorded: a mail that cannot be sent is
        undone and logged, and the payment and the other mails stay."""
        emails = [email for email in users.mapped('email') if deliverable_email(email)]
        if not emails or not self.env['liwan.entitlement.service']._liwan_may_act_outward():
            return
        arabic, english = TEAM_TEXTS[kind]
        values = {'reference': self.reference, 'date': fields.Date.to_string(reference_date)}
        for recipients in split_every(MAX_RECIPIENTS, emails):
            try:
                with self.env.cr.savepoint():
                    self.env['liwan.mail.send']._liwan_send(
                        self._name, self.id, MAIL_KIND, recipients, f'{TEAM_SUBJECTS[kind]}: {self.reference}',
                        Markup('<p dir="rtl">{}</p><p dir="ltr">{}</p>').format(escape(arabic % values), escape(english % values)),
                    )
            except UserError as error:
                _logger.warning('subscription %s team notice %s not mailed: %s', self.id, kind, error)

    def _liwan_claim_notice(self, kind, reference_date, step, audience):
        """The new sent-log row, or None when this notice was sent before. Run inside the savepoint that undoes it
        when the delivery fails."""
        values = {
            'subscription_id': self.id, 'kind': kind, 'reference_date': reference_date, 'step': step, 'audience': audience,
        }
        Notice = self.env['liwan.subscription.notice']
        # The look-up spares the log an error line for every hourly run; the unique key still decides a race.
        if Notice.search_count([(name, '=', value) for name, value in values.items()], limit=1):
            return None
        try:
            with self.env.cr.savepoint(), gate.opened('liwan.subscription.notice'):
                return Notice.create(values)
        except IntegrityError as error:
            if 'notice_once' in (getattr(getattr(error, 'diag', None), 'constraint_name', '') or ''):
                return None
            raise

    def _liwan_notify_seller(self, kind, reference_date, step):
        """The bell of the seller, once; the sent log keeps the notice even when the seller is archived and nobody is rung.
        True when the notice was new."""
        with self.env.cr.savepoint():
            if not self._liwan_claim_notice(kind, reference_date, step, 'seller'):
                return False
            user = self.user_id
            if user.active:
                self.env['liwan.notify.service']._liwan_deliver(
                    self._name, self.id, KIND, user.partner_id, self.reference,
                    key=f'{KIND}:{self.id}:{kind}:{reference_date}:{step}',
                    values={'liwan_subscriptions_event': kind, 'liwan_subscriptions_reference': self.reference},
                )
            return True

    def _liwan_notify_customer(self, kind, reference_date, step):
        settings = self.env['liwan.subscriptions.settings']._liwan_current()
        email = self.partner_id.email or self.partner_id.commercial_partner_id.email
        if not (
            settings.customer_notices_enabled and deliverable_email(email)
            and self.env['liwan.entitlement.service']._liwan_may_act_outward()
        ):
            return
        try:
            with self.env.cr.savepoint() as savepoint:
                notice = self._liwan_claim_notice(kind, reference_date, step, 'customer')
                if not notice:
                    return
                date_str = fields.Date.to_string(reference_date) or ''
                template_values = {
                    'reference': self.reference or '',
                    'date': date_str,
                    'company_name': self.company_id.name or '',
                    'customer_name': self.partner_id.name or '',
                }
                rendered = self.env['liwan.message.template.registry']._liwan_render_email(
                    f'subscriptions.{kind}', template_values, company=self.company_id,
                )
                if rendered is not None:
                    subject = rendered['subject']
                    blocks = []
                    body_ar = rendered.get('body_ar_html')
                    if body_ar and str(body_ar).strip():
                        blocks.append(Markup('<div dir="rtl">{}</div>').format(body_ar))
                    body_en = rendered.get('body_en_html')
                    if body_en and str(body_en).strip():
                        blocks.append(Markup('<div dir="ltr">{}</div>').format(body_en))
                    body = Markup('<hr/>').join(blocks)
                else:
                    arabic, english = CUSTOMER_TEXTS[kind]
                    values = {'reference': self.reference, 'date': date_str}
                    subject = f'{SUBJECTS[kind]}: {self.reference}'
                    body = Markup('<p dir="rtl">{}</p><p dir="ltr">{}</p>').format(
                        escape(arabic % values), escape(english % values),
                    )
                mail = self.env['liwan.mail.send']._liwan_send(
                    self._name, self.id, MAIL_KIND, [email], subject, body,
                )
                if not mail:
                    # No sender address is set up: nothing was queued, so the claim is undone.
                    savepoint.rollback()
                    return
                with gate.opened('liwan.subscription.notice'):
                    notice.mail_id = mail.id
        except LiwanMailRefused as refusal:
            _logger.warning('subscription %s notice %s held: %s', self.id, kind, refusal.code)
