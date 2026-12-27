# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Payment reminders: the company's schedule of reminder days and the daily run that mails each customer the pay link.

The schedule lives on ``liwan.finance.settings`` (``payment_reminders_enabled`` and its steps); each step is a number of
days relative to a customer invoice's due date. The daily cron mails the customer of every posted, unpaid customer
invoice of a company whose schedule is on, through the tenant mail contract of ``liwan_notify``, and logs one row per
step sent so a step leaves at most once per due date.
"""
import logging
from datetime import timedelta

from markupsafe import Markup
from psycopg2 import IntegrityError
from psycopg2.errors import SerializationFailure

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import format_amount

from .res_company import ZATCA_MODE_FIELD
from odoo.addons.liwan_finance.serializers.zatca import is_other_environment_invoice
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_send import document_mail_address
from odoo.addons.liwan_platform.models.usage_window import BILLING_TIMEZONE

_logger = logging.getLogger(__name__)

OFFSET_MIN = -30
OFFSET_MAX = 90
MAX_STEPS = 6
DEFAULT_OFFSETS = (-3, 0, 7)
# A due step older than this many days is not sent: switching reminders on never floods customers with old steps.
CATCH_UP_DAYS = 3
MAIL_KIND = 'finance.payment_reminder'
MAIL_TEMPLATE = 'liwan_finance.payment_reminder_mail'
PAY_BUTTON_STYLE = (
    'display: inline-block; padding: 10px 20px; background-color: #14102a; '
    'color: #ffffff; text-decoration: none; border-radius: 6px;'
)
REMINDABLE_PAYMENT_STATES = ('not_paid', 'partial')
ENABLED_KEY = 'payment_reminders_enabled'
OFFSETS_KEY = 'payment_reminder_offsets'
UNIQUE_STEP_CONSTRAINT = 'step_once'
PAYMENTS_FEATURE = 'payments.enabled'
# Commit the mails queued so far after this many invoices of one company, so a large company never holds one long
# transaction (and its row locks) for the whole run.
COMMIT_EVERY = 50


def stored_offsets(row):
    """The sorted reminder days of settings ``row``."""
    return sorted(row.payment_reminder_step_ids.mapped('offset_days'))


def reminder_changes(row, reminders):
    """``{key: (before, after)}`` of the reminder values in ``reminders`` that differ from ``row``."""
    changes = {}
    if ENABLED_KEY in reminders and row[ENABLED_KEY] != reminders[ENABLED_KEY]:
        changes[ENABLED_KEY] = (row[ENABLED_KEY], reminders[ENABLED_KEY])
    if OFFSETS_KEY in reminders:
        before = stored_offsets(row)
        if before != reminders[OFFSETS_KEY]:
            changes[OFFSETS_KEY] = (before, reminders[OFFSETS_KEY])
    return changes


def replace_steps(row, offsets):
    """Make the steps of settings ``row`` exactly ``offsets``, keeping the steps that stay."""
    steps = row.payment_reminder_step_ids
    steps.filtered(lambda step: step.offset_days not in offsets).unlink()
    kept = set(steps.exists().mapped('offset_days'))
    row.env['liwan.finance.payment.reminder.step'].create([
        {'settings_id': row.id, 'offset_days': offset} for offset in offsets if offset not in kept
    ])
    row.invalidate_recordset(['payment_reminder_step_ids'])


class LiwanFinancePaymentReminderStep(models.Model):
    """One reminder day of a company's schedule, relative to the invoice due date."""
    _name = 'liwan.finance.payment.reminder.step'
    _description = 'LiwanOS finance payment reminder step'
    _liwan_scope = 'company'
    _order = 'offset_days'

    settings_id = fields.Many2one('liwan.finance.settings', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='settings_id.company_id', store=True, index=True)
    offset_days = fields.Integer(required=True)

    _offset_once = models.Constraint('UNIQUE(settings_id, offset_days)', 'each reminder day appears once')

    @api.constrains('offset_days')
    def _check_offset_days(self):
        for step in self:
            if not OFFSET_MIN <= step.offset_days <= OFFSET_MAX:
                raise ValidationError(self.env._(
                    'A reminder day lies between %(low)s and %(high)s days of the due date.', low=OFFSET_MIN, high=OFFSET_MAX,
                ))


class LiwanFinancePaymentReminder(models.Model):
    """One reminder step sent for a customer invoice, and the engine of the daily run (``_liwan_run_payment_reminders``).

    Only the cron writes these rows, and ``account.move._liwan_redirect_payment_reminders`` removes those of a mail it
    cancels. ``(move_id, offset_days, due_date)`` is unique, so a step is sent at most once per
    due date. Each invoice is locked (skipped when another transaction holds it) before its payment state is read again,
    and two overlapping runs that still meet fail the loser's insert, which rolls its mail back with it.
    """
    _name = 'liwan.finance.payment.reminder'
    _description = 'LiwanOS finance payment reminder sent'
    _liwan_scope = 'company'
    _order = 'id desc'

    move_id = fields.Many2one('account.move', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='move_id.company_id', store=True, index=True)
    offset_days = fields.Integer(required=True)
    due_date = fields.Date(required=True)
    mail_id = fields.Many2one('mail.mail', ondelete='set null')

    _step_once = models.Constraint(
        'UNIQUE(move_id, offset_days, due_date)', 'a reminder step is sent once per invoice due date',
    )

    @api.model
    def _liwan_run_payment_reminders(self):
        """The daily run: each company whose schedule is on, in its own company context. The mails queued so far are
        committed after each company and every ``COMMIT_EVERY`` invoices; every database step runs inside a savepoint, so
        a failing company is logged and the others still run. The run stops once the cron's time is up; the next run
        picks up the steps left."""
        cron = self.env['ir.cron']
        rows = self.env['liwan.finance.settings'].search([(ENABLED_KEY, '=', True)], order='company_id')
        cron._commit_progress(remaining=len(rows))
        for row in rows:
            company = row.company_id
            try:
                self.with_company(company)._liwan_remind_company(row)
            except Exception:
                _logger.exception('finance payment reminders failed for company %s', company.id)
            if cron._commit_progress(1) <= 0:
                return

    @api.model
    def _liwan_today(self, company):
        """Today in ``company``'s timezone."""
        return fields.Date.context_today(self.with_context(tz=company.partner_id.tz or BILLING_TIMEZONE))

    @api.model
    def _liwan_remind_company(self, row):
        with self.env.cr.savepoint():
            plan = self._liwan_plan(row)
        if not plan:
            return
        moves, offsets, today, pay_open, sent = plan
        cron = self.env['ir.cron']
        for index, move in enumerate(moves, 1):
            # A database error here is rolled back with the savepoint, so the caller's commit still finds a usable
            # transaction; the sending step keeps its own savepoint, and no commit runs inside either.
            with self.env.cr.savepoint():
                step = self._liwan_due_step(move.invoice_date_due, move.invoice_date, offsets, today)
                due = step is not None and (move.id, move.invoice_date_due, step) not in sent
            if due and not self._liwan_remind_invoice(move, step, today, pay_open):
                return
            if index % COMMIT_EVERY == 0 and cron._commit_progress(0) <= 0:
                return

    @api.model
    def _liwan_plan(self, row):
        """``(moves, offsets, today, pay_open, sent)`` of the company of ``row``, or None when it sends nothing this run."""
        company = row.company_id
        entitlements = self.env['liwan.entitlement.service'].with_company(company)
        if not entitlements._liwan_feature_write('finance.enabled'):
            return None
        offsets = stored_offsets(row)
        if not offsets:
            return None
        sender, refusal = self.env['liwan.mail.send']._liwan_sender_or_refusal()
        if refusal:
            _logger.warning('finance payment reminders for company %s held: %s', company.id, refusal.code)
            return None
        if not sender:
            _logger.info('finance payment reminders for company %s skipped: no sender address is configured', company.id)
            return None
        today = self._liwan_today(company)
        moves = self.env['account.move'].search([
            ('company_id', '=', company.id),
            ('move_type', '=', 'out_invoice'),
            ('state', '=', 'posted'),
            ('payment_state', 'in', REMINDABLE_PAYMENT_STATES),
            ('amount_residual', '>', 0),
            ('invoice_date_due', '<=', today - timedelta(days=offsets[0])),
            ('invoice_date_due', '>=', today - timedelta(days=offsets[-1] + CATCH_UP_DAYS)),
        ], order='id')
        sent = {
            (log.move_id.id, log.due_date, log.offset_days)
            for log in self.search([('move_id', 'in', moves.ids)])
        }
        return moves, offsets, today, entitlements._liwan_feature_write(PAYMENTS_FEATURE), sent

    @api.model
    def _liwan_due_step(self, due_date, invoice_date, offsets, today):
        """The latest step whose day has come, when it came within the catch-up window; else None. An earlier step is
        never sent after a later one, and a step whose day lies before the invoice date does not exist for it."""
        reached = [
            offset for offset in offsets
            if due_date + timedelta(days=offset) <= today
            and not (invoice_date and due_date + timedelta(days=offset) < invoice_date)
        ]
        if not reached:
            return None
        latest = reached[-1]
        if due_date + timedelta(days=latest) < today - timedelta(days=CATCH_UP_DAYS):
            return None
        return latest

    @api.model
    def _liwan_remind_invoice(self, move, step, today, pay_open):
        """Send ``step`` for ``move``; False when the company may not send any more this run."""
        try:
            with self.env.cr.savepoint():
                return self._liwan_send_reminder(move, step, today, pay_open)
        except LiwanMailRefused as refusal:
            _logger.warning('finance payment reminders for company %s stopped: %s', move.company_id.id, refusal.code)
            return False
        except IntegrityError as error:
            constraint = getattr(getattr(error, 'diag', None), 'constraint_name', '') or ''
            if UNIQUE_STEP_CONSTRAINT not in constraint:
                _logger.exception('finance payment reminder failed for invoice %s', move.id)
            return True
        except SerializationFailure:
            _logger.info('finance payment reminder for invoice %s left to the next run: it changed during this run', move.id)
            return True
        except Exception:
            _logger.exception('finance payment reminder failed for invoice %s', move.id)
            return True

    @api.model
    def _liwan_send_reminder(self, move, step, today, pay_open):
        email = move._liwan_reminder_email()
        if not email:
            _logger.debug('finance payment reminder skipped for invoice %s: no deliverable customer email', move.id)
            return True
        if not move.try_lock_for_update(allow_referencing=True):
            _logger.info('finance payment reminder for invoice %s left to the next run: the invoice is busy', move.id)
            return True
        move.invalidate_recordset(['state', 'payment_state', 'amount_residual'])
        if not move._liwan_remindable():
            return True
        log = self.create({'move_id': move.id, 'offset_days': step, 'due_date': move.invoice_date_due})
        log.flush_recordset()
        values = {
            'company_name': move.company_id.name or '',
            'number': move.name or '',
            'amount': format_amount(self.env, move.amount_residual, move.currency_id),
            'due_date': fields.Date.to_string(move.invoice_date_due) or '',
            'customer_name': move.partner_id.name or '',
        }
        rendered = self.env['liwan.message.template.registry']._liwan_render_email(
            MAIL_KIND, values, company=move.company_id,
        )
        if rendered is not None:
            subject = rendered['subject']
            body = self._liwan_custom_body(rendered, move, pay_open)
        else:
            subject = f'تذكير بالدفع: {move.name} / Payment reminder: {move.name}'
            body = self._liwan_body(move, today, pay_open)
        mail = self.env['liwan.mail.send']._liwan_send(
            move._name, move.id, MAIL_KIND, [email], subject, body,
        )
        if not mail:
            # The sender went away between the company check and this send: undo the log row with the savepoint.
            message = 'No sender address is configured.'
            raise LiwanMailRefused(message, 'no_sender')
        log.mail_id = mail.id
        return True

    @api.model
    def _liwan_pay_link(self, move, pay_open):
        """The online pay link when the tenant takes online payments and the invoice can be paid, else None."""
        payable = pay_open and move._liwan_pay_state() == 'payable'
        return f'{move.get_base_url()}{move.get_portal_url()}' if payable else None

    @api.model
    def _liwan_custom_body(self, rendered, move, pay_open):
        """Compose a customized template's HTML body, keeping only non-empty language blocks and appending the pay CTA."""
        link = self._liwan_pay_link(move, pay_open)
        ar_pay_link = (
            Markup(
                '<p><a href="{link}" style="{style}">ادفع الآن</a></p>'
                '<p>أو افتح هذا الرابط: <a href="{link}">{link}</a></p>',
            ).format(link=link, style=PAY_BUTTON_STYLE)
            if link else Markup('')
        )
        en_pay_link = (
            Markup(
                '<p><a href="{link}" style="{style}">Pay now</a></p>'
                '<p>Or open this link: <a href="{link}">{link}</a></p>',
            ).format(link=link, style=PAY_BUTTON_STYLE)
            if link else Markup('')
        )
        blocks = []
        body_ar = rendered.get('body_ar_html')
        if body_ar and str(body_ar).strip():
            blocks.append(Markup('<div dir="rtl">{}{}</div>').format(body_ar, ar_pay_link))
        body_en = rendered.get('body_en_html')
        if body_en and str(body_en).strip():
            blocks.append(Markup('<div dir="ltr">{}{}</div>').format(body_en, en_pay_link))
        if not blocks and link:
            blocks.append(Markup('<div dir="rtl">{}</div>').format(ar_pay_link))
            blocks.append(Markup('<div dir="ltr">{}</div>').format(en_pay_link))
        return Markup('<hr/>').join(blocks)

    @api.model
    def _liwan_body(self, move, today, pay_open):
        """The bilingual body; the pay link only when the tenant takes online payments and the invoice can be paid."""
        return self.env['ir.qweb']._render(MAIL_TEMPLATE, {
            'company_name': move.company_id.name,
            'number': move.name,
            'amount': format_amount(self.env, move.amount_residual, move.currency_id),
            'due_date': fields.Date.to_string(move.invoice_date_due),
            'days_late': (today - move.invoice_date_due).days,
            'link': self._liwan_pay_link(move, pay_open),
        })


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _liwan_remindable(self):
        """Whether something of this posted customer invoice is still to be paid. One of another ZATCA environment than its
        company's is no real invoice, so nobody is asked to pay it."""
        self.ensure_one()
        return (
            self.move_type == 'out_invoice' and self.state == 'posted'
            and self.payment_state in REMINDABLE_PAYMENT_STATES and self.amount_residual > 0
            and not is_other_environment_invoice(self)
        )

    def _liwan_reminder_email(self):
        """The address the reminders of this invoice go to, or None when there is no deliverable one."""
        self.ensure_one()
        return document_mail_address(self.partner_id, self.commercial_partner_id)

    def _liwan_reminder_email_missing(self):
        """Whether the schedule of its company would remind this invoice but has no address to send to."""
        self.ensure_one()
        return bool(
            self._liwan_remindable() and not self._liwan_reminder_email()
            and self.env['liwan.finance.settings']._liwan_row(self.company_id)[ENABLED_KEY],
        )

    def _liwan_cancel_payment_reminders(self):
        """These invoices are no longer to be reminded: their reminders that may still leave are cancelled."""
        self.env['liwan.mail.send']._liwan_cancel_queued(self._name, self.ids, MAIL_KIND)

    def _liwan_redirect_payment_reminders(self):
        """These invoices are addressed to another partner now: their reminders that may still leave are cancelled and
        their steps forgotten, so the next run sends them to the new address. A step whose mail left stays sent."""
        waiting = self.env['liwan.finance.payment.reminder'].search([('move_id', 'in', self.ids)]).filtered(
            lambda log: log.mail_id and log.mail_id.state != 'cancel',
        )
        self._liwan_cancel_payment_reminders()
        waiting.filtered(lambda log: log.mail_id.state == 'cancel').unlink()

    def _invoice_paid_hook(self):
        """An invoice just paid (or on its way to be)."""
        result = super()._invoice_paid_hook()
        self._liwan_cancel_payment_reminders()
        return result

    def button_draft(self):
        """An invoice reset to draft. ``button_cancel`` resets a posted invoice through here before it cancels it."""
        result = super().button_draft()
        self._liwan_cancel_payment_reminders()
        return result


class MailMail(models.Model):
    _inherit = 'mail.mail'

    def _send(self, auto_commit=False, raise_exception=False, smtp_session=None, alias_domain_id=False,
              mail_server=False, post_send_callback=None):
        """Check each reminder again right before it leaves: a mail that waited while its company moved to another ZATCA
        environment would ask the customer to pay a test invoice. It is cancelled, and stock skips it.

        Reminders pass one at a time over the same connection. With ``auto_commit`` stock commits after each, so every check
        reads what was committed by then; the first commit here ends a snapshot older than the connection.
        """
        reminders = self.filtered(lambda mail: mail.liwan_kind == MAIL_KIND and mail.model == 'account.move')
        options = {
            'auto_commit': auto_commit, 'raise_exception': raise_exception, 'smtp_session': smtp_session,
            'alias_domain_id': alias_domain_id, 'mail_server': mail_server, 'post_send_callback': post_send_callback,
        }
        others = self - reminders
        result = super(MailMail, others)._send(**options) if others or not reminders else True
        if reminders and auto_commit:
            self.env.cr.commit()
        for mail in reminders:
            mail._liwan_cancel_foreign_reminder()
            super(MailMail, mail)._send(**options)
        return result

    def _liwan_cancel_foreign_reminder(self):
        """Cancel this reminder when its invoice belongs to another ZATCA environment than its company is in now."""
        move = self.env['account.move'].browse(self.res_id).exists()
        move.company_id.invalidate_recordset([ZATCA_MODE_FIELD])
        if move and is_other_environment_invoice(move):
            move._liwan_cancel_payment_reminders()
            _logger.info('finance payment reminder mail %s of invoice %s cancelled: another ZATCA environment', self.id, move.id)


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _reconcile_post_hook(self, data):
        """An invoice settled in full by a credit note becomes ``reversed``, which stock Odoo does not pass to
        ``_invoice_paid_hook``."""
        super()._reconcile_post_hook(data)
        data['not_paid_invoices'].filtered(
            lambda invoice: invoice.payment_state == 'reversed',
        )._liwan_cancel_payment_reminders()
