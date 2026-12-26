# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar

from markupsafe import escape

from odoo import models
from odoo.exceptions import UserError

from odoo.addons.liwan_api.serializers.user import DEFAULT_LANG
from odoo.addons.liwan_finance.serializers.zatca import (
    ZATCA_FORMAT_CODE,
    is_sendable_document,
    zatca_document,
)

# Set to exactly ``1`` in the environment of the Odoo process by the operator of a test installation (staging), and only there.
# The bring-up refuses it outside staging (deploy/release/bringup.py). Never a database setting.
TEST_DOCUMENTS_VARIABLE = 'LIWAN_ZATCA_TEST_DOCUMENTS'
STOCK_JOURNAL_LOGGER = 'odoo.addons.l10n_sa_edi.models.account_journal'
# Both customer names of a refusal and its advice fit the text the API returns (``serializers/zatca.py``, ``MAX_LOCAL_TEXT``).
MAX_BUYER_NAME = 36
_REDACT_GATEWAY_PAYLOAD = ContextVar('liwan_finance.zatca.redact_gateway_payload', default=False)
_COMPLIANCE_LOG_FORMATS = {
    'ZATCA_ERROR: Compliance API returned an error for journal=%s (id=%s, company_id=%s, file=%s, error=%s)':
        'ZATCA_ERROR: Compliance API returned an error for journal=%s (id=%s, company_id=%s, file=%s)',
    ('ZATCA_ERROR: Compliance validation failed for journal=%s '
     '(id=%s, company_id=%s, file=%s, status=%s, error_messages=%s)'):
        'ZATCA_ERROR: Compliance validation failed for journal=%s (id=%s, company_id=%s, file=%s)',
}


class _GatewayPayloadFilter(logging.Filter):
    def filter(self, record):
        if not _REDACT_GATEWAY_PAYLOAD.get():
            return True
        # Stock logs these gateway-supplied values during onboarding. Keep local diagnostics,
        # never the echoed credentials or untrusted validation status and messages.
        if record.funcName == '_l10n_sa_get_csid_error' and record.msg == 'Failed to obtain CSID: %s':
            record.msg = 'Failed to obtain ZATCA CSID (response details withheld)'
            record.args = ()
        elif record.funcName == '_l10n_sa_run_compliance_checks' and record.msg in _COMPLIANCE_LOG_FORMATS:
            record.msg = _COMPLIANCE_LOG_FORMATS[record.msg]
            record.args = record.args[:4]
        return True


logging.getLogger(STOCK_JOURNAL_LOGGER).addFilter(_GatewayPayloadFilter())


def test_documents_allowed():
    """Whether this installation issues documents through a link to a ZATCA test environment (sandbox or simulation)."""
    return os.environ.get(TEST_DOCUMENTS_VARIABLE) == '1'


def _buyer_name(partner):
    """The name of ``partner`` for a stored refusal: escaped, because stock keeps the error as HTML, and without braces,
    because the serializer hides a text that has them as a dumped response."""
    name = ' '.join((partner.display_name or '').split()).replace('{', '(').replace('}', ')')
    return escape(name if len(name) <= MAX_BUYER_NAME else f'{name[:MAX_BUYER_NAME - 1]}…')


@contextmanager
def _omit_gateway_log_payloads():
    token = _REDACT_GATEWAY_PAYLOAD.set(True)
    try:
        yield
    finally:
        _REDACT_GATEWAY_PAYLOAD.reset(token)


class AccountEdiFormat(models.Model):
    _inherit = 'account.edi.format'

    def _is_compatible_with_journal(self, journal):
        """ZATCA e-invoicing is a duty of an establishment registered for VAT only.

        Odoo's EDI format extension point (account_edi/models/account_edi_format.py:79). Stock enables every
        compatible format on a journal (account_edi/models/account_journal.py:75), so without this a company that is
        not registered carries the format on its sale journals and ``_check_move_configuration`` refuses each of its
        invoices and credit notes. ``account.journal`` recomputes the link when the registration changes. A journal
        that issued ZATCA documents keeps the format after its establishment leaves the registration: a credit note
        of one of those invoices is still sent (``_liwan_zatca_covers``). A demo workspace sends nothing outward, so
        there no journal takes the format.
        """
        compatible = super()._is_compatible_with_journal(journal)
        if self.code != ZATCA_FORMAT_CODE or not compatible:
            return compatible
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return False
        if journal.company_id and journal.company_id._liwan_vat_registered():
            return True
        return bool(self.env['account.edi.document'].search_count([
            ('edi_format_id', '=', self.id), ('move_id.journal_id', 'in', journal._origin.ids),
        ], limit=1))

    def _liwan_zatca_covers(self, move):
        """Whether ZATCA handles ``move``: its establishment is registered for VAT, the move already has a ZATCA
        document (issued while it was registered), which keeps its submission and its content, or it is the credit
        note of an invoice that has one (``account.move._liwan_credited_invoice``), which stays a VAT document
        whatever the registration says today. In a demo workspace, which sends nothing outward, it handles none."""
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return False
        return move.company_id._liwan_vat_registered() or any(
            document.edi_format_id == self for document in (move + move._liwan_credited_invoice()).edi_document_ids
        )

    def _get_move_applicability(self, move):
        # Odoo's EDI format extension point (account_edi/models/account_edi_format.py:55).
        # Wrap only Saudi posting. The stock cron and immediate processing use this callback.
        if self.code == ZATCA_FORMAT_CODE and not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            # A move of a demo workspace gets no document. One that already waits keeps a callback that only refuses it,
            # because stock marks a job that has no callback as sent (``account_edi/models/account_edi_document.py:186-189``).
            return {'post': self._liwan_refuse_demo_post} if zatca_document(move).state == 'to_send' else None
        if self.code == ZATCA_FORMAT_CODE and not self._liwan_zatca_covers(move):
            # A journal that issued ZATCA documents keeps the format; a new move of an establishment that is no
            # longer registered is neither checked nor sent.
            return None
        callbacks = super()._get_move_applicability(move)
        if self.code != ZATCA_FORMAT_CODE or not callbacks or not callbacks.get('post'):
            return callbacks
        post = callbacks['post']

        def guarded_post(invoice):
            company = invoice.company_id
            if invoice.journal_id.company_id != company:
                return {invoice: {'error': self.env._('The ZATCA journal belongs to a different company.'), 'blocking_level': 'error'}}
            if not company._liwan_try_lock_zatca():
                return {invoice: {'error': self.env._('Another ZATCA operation is running for this company.'), 'blocking_level': 'warning'}}
            # The one place every send passes (the hourly cron, the manual routes): a document goes only to the
            # environment it was created in. The error keeps the callbacks in place, because stock marks a job that
            # has no callback as sent without sending anything (``account_edi/models/account_edi_document.py:186-189``).
            if not is_sendable_document(zatca_document(invoice), company):
                # Without a chain index the invoice was never accepted or answered and returns to draft (a post that
                # raced the switch left the old stamp): posting it again stamps the new document with this environment.
                if not invoice.l10n_sa_chain_index:
                    error = self.env._(
                        'The document was created in another ZATCA environment and is never sent to this one. '
                        'Reset the invoice to draft and post it again.',
                    )
                else:
                    error = self.env._('The document belongs to another ZATCA environment and is never sent to this one.')
                return {invoice: {'error': error, 'blocking_level': 'error'}}
            if invoice.journal_id._liwan_zatca_test_link():
                # Posted while test documents were allowed here, and they no longer are.
                invoice._liwan_free_zatca_test_document()
                error = self.env._(
                    'The journal is linked to a ZATCA test environment, so nothing is sent. '
                    'Reset the invoice to draft, link the journal in the production environment and post it again.',
                )
                return {invoice: {'error': error, 'blocking_level': 'error'}}
            if buyer_error := self._liwan_buyer_error(invoice):
                return {invoice: {'error': buyer_error, 'blocking_level': 'error'}}
            with _omit_gateway_log_payloads():
                return post(invoice)

        return {**callbacks, 'post': guarded_post}

    # Local workaround over Odoo: a test link is no link (docs/odoo-update-assessment.md, section 9, entry 10).
    # Works around: ``_l10n_sa_ready_to_submit_einvoices`` in l10n_sa_edi/models/account_journal.py, which only asks whether
    # the journal has a certificate, whichever ZATCA environment issued it.
    # Removal rule: when stock tells a test link from a production one, remove this override and follow Odoo.
    def _check_move_configuration(self, move):
        """Refuse to post a document whose journal is linked to a test environment that does not count here."""
        errors = super()._check_move_configuration(move)
        if self.code == ZATCA_FORMAT_CODE and move.journal_id._liwan_zatca_test_link():
            errors.append(self.env._(
                '- The Journal (%s) is linked to a ZATCA test environment. Link it in the production environment and try again.',
                move.journal_id.name,
            ))
        return errors

    # Local workaround over Odoo: the ZATCA buyer gate (listed in docs/odoo-update-assessment.md).
    # Works around: ``_add_invoice_config_vals`` in account_edi_ubl_cii/models/account_edi_xml_ubl_20.py, which names the
    # contact's present customer (``partner_id``) as the buyer of a document booked on ``commercial_partner_id``, and the
    # stock credit and debit note wizards, which book a note on the contact's present customer.
    # Removal rule: when stock names the booked customer in the XML, remove the check of the present customer; when stock
    # books a note on the customer of the document it corrects, remove the check of the original. Then follow Odoo.
    def _liwan_buyer_error(self, invoice):
        """Why ZATCA would get the wrong buyer for ``invoice``, with what the user can do about it, or None.

        A note goes to the customer that the items of the document it corrects name: the header of a document whose customer
        joined a company may still name the customer that joined. That is checked first: undoing the change of the contact
        does not book a note again. A note with a chain index is not compared: ZATCA may already have it, so it is sent
        again as it was, even if its original was booked again since.

        The text is stored once and read by every user, while a manual send runs in English and the cron in no language,
        so it is in Arabic, the language of the UI unless a user picks another one, wherever Arabic is installed. A draft
        cannot always be had (a payment, a locked period, a chain index as in ``zatca_content_final``), so undoing the
        change comes first; the draft form keeps the contact selected, so the text names the customer to choose.
        """
        env = self.with_context(lang=self.env['res.lang']._get_code(DEFAULT_LANG) or 'en_US').env
        booked = invoice.commercial_partner_id
        present = invoice.partner_id.commercial_partner_id
        Partner = env['res.partner']
        corrected = Partner.union(*(
            Partner._liwan_booked_customer(move).commercial_partner_id for move in invoice.reversed_entry_id | invoice.debit_origin_id
        ))
        original = (corrected - booked)[:1]
        if original and not invoice.l10n_sa_chain_index:
            return env._(
                'Booked for %(booked)s, not the customer of the invoice it corrects. '
                'Reset it to draft (cancel any payment first), choose %(original)s, save and post.',
                booked=_buyer_name(booked), original=_buyer_name(original),
            )
        if booked == present:
            return None
        names = {'booked': _buyer_name(booked), 'present': _buyer_name(present)}
        if invoice.l10n_sa_chain_index:
            return env._(
                'Booked for %(booked)s but its contact is now under %(present)s. '
                'It cannot return to draft: undo the change of the contact, then send again.', **names,
            )
        return env._(
            'Its contact is now under %(present)s. Undo that change and send again, or, '
            'if it can return to draft, choose %(booked)s as booked, save and post.', **names,
        )

    def _liwan_refuse_demo_post(self, invoice):
        return {invoice: {'error': self.env._('A demo workspace sends nothing to ZATCA.'), 'blocking_level': 'error'}}


class ZatcaOtpWizard(models.TransientModel):
    _inherit = 'l10n_sa_edi.otp.wizard'

    def validate(self):
        self.ensure_one()
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            raise UserError(self.env._('A demo workspace sends nothing to ZATCA.'))
        company = self.journal_id.company_id
        if company != self.env.company:
            raise UserError(self.env._('The ZATCA journal belongs to a different company.'))
        if not company._liwan_try_lock_zatca():
            raise UserError(self.env._('Another ZATCA operation is running for this company.'))
        with _omit_gateway_log_payloads():
            return super().validate()
