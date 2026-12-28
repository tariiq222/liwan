# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""ZATCA e-invoicing (Fatoora phase 2) onboarding, environment switching and submission, driven through stock ``l10n_sa_edi``.

Stock needs rights no finance group has (``res.company``, ``account.journal`` and ``ir.sequence`` writes,
system-only fields), so ``_liwan_elevated`` below is the one elevated entry of this module: the
documented R7 case "finance ZATCA e-invoicing". Every caller checks its capability and resolves the
company, journal or invoice inside the current company before elevating; whoever writes also holds the
company ZATCA lock. A switch and the count of the test documents cover the branches of the current company
too, which a session on the root cannot read by itself. No key material, CSR, CSID or raw ZATCA response leaves this model.
"""
import logging
import re

from odoo import api, fields, models
from odoo.exceptions import MissingError, UserError

from .posting_gate import attempt, zatca_not_onboarded
from .res_company import (
    PRODUCTION_API_MODE,
    SAUDI_COUNTRY_CODE,
    ZATCA_ENVIRONMENT_PERMISSION,
    ZATCA_ENVIRONMENT_ROOT_ONLY,
    ZATCA_MODE_CHANGE_CONTEXT,
    ZATCA_MODE_FIELD,
    ZATCA_MODE_LADDER,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.serializers.common import iso, ref
from odoo.addons.liwan_finance.serializers.zatca import (
    ZATCA_FORMAT_CODE,
    count_test_documents,
    count_zatca_chain_holders,
    dump_zatca_backlog,
    dump_zatca_submission,
    plain_text,
    retry_allowed_at,
    unauthorized_documents,
    zatca_document,
)

_logger = logging.getLogger(__name__)

ONBOARDING_UNAVAILABLE = 'ZATCA could not be reached; try again later'
ONBOARDING_FAILED = 'ZATCA refused the onboarding'
# What the certificate request needs from the company (stock asks for these and names them in English when one is missing).
CSR_COMPANY_FIELDS = ('vat', 'street', 'city', 'state_id')
# Stock turns every onboarding failure into one text (English: the wizard runs with lang en_US). A "[NNN]"
# marker other than 400 is an HTTP answer stock did not interpret (its text may hold the raw body), and a
# requests exception shows as its own text. Neither the raw response nor the OTP is echoed.
STATUS_MARKER = re.compile(r'\[(\d{3})\]')
TRANSPORT_TEXT = re.compile(r'timed out|timeout|connection|max retries|name or service|temporary failure|ssl', re.IGNORECASE)
BUSY_TEXT = 'being sent by another process'
INVALID_OTP = re.compile(r'invalid[ -]+otp', re.IGNORECASE)
EXPIRED_OTP = re.compile(r'otp[^.]*expired|expired[^.]*otp', re.IGNORECASE)
SALE_MOVE_TYPES = ('out_invoice', 'out_refund')
INVOICE_MOVE_TYPES = (*SALE_MOVE_TYPES, 'in_invoice', 'in_refund')


class LiwanFinanceZatca(models.AbstractModel):
    _name = 'liwan.finance.zatca'
    _description = 'LiwanOS finance ZATCA e-invoicing'

    @api.model
    def _liwan_lock_environment(self, company):
        if not company._liwan_try_lock_zatca():
            raise ApiError(409, 'zatca_environment_busy', 'another ZATCA operation is running for this company')

    @api.model
    def _liwan_elevated(self):
        """The single documented R7 elevation helper for ZATCA environment, onboarding and submission flows."""
        return self.sudo().with_context(lang='en_US')

    @api.model
    def _liwan_with_branches(self, company):
        """``company`` after every branch under it, archived ones included, elevated: a branch's records are past the fence of
        a session on the root. The caller has checked its capability in ``company``."""
        companies = self._liwan_elevated().env['res.company'].with_context(active_test=False)
        return companies.search([('id', 'child_of', company.id)], order='parent_path desc')

    @api.model
    def _liwan_test_document_count(self):
        """The accepted test documents of the current company and its branches: what a switch asks its user to acknowledge.

        The route also admits a grant held in a branch only. That reader counts what their own access shows.
        """
        company = self.env.company
        if self.env['liwan.access.service']._liwan_has_capability(self.env.user, 'finance.zatca.read', company=company):
            company = self._liwan_with_branches(company)
        return count_test_documents(company)

    @api.model
    def _liwan_request_environment(self, mode, acknowledged=False, acknowledged_test_documents=None):
        """Switch the ZATCA environment of the establishment after capability, country and lock checks.

        The environment is the root company's: a session on a branch is refused, and a switch takes every branch along,
        archived ones included. Every check below therefore covers the branches too, before the root, and a refusal names
        the branch in ``details.branch``.

        A company only moves forward (sandbox, simulation, production), the sandbox straight to production included,
        and a move never comes back, so every forward move needs the company profile complete and no document
        waiting (stock clears the journal certificates on the switch and then refuses a journal that still holds a
        chain index, and a document that waits would be sent to the later environment). Every document is then an
        accepted one: those a test environment accepted stay test documents, are never sent to the later environment,
        and the user acknowledges them by their count (``acknowledged_test_documents`` is the count the user saw). Production is
        final, so stock's credential and hash reset never runs on a production company, and entering it also needs the
        acknowledgement of responsibility, which the audit trail records with the switch.
        """
        self.env['liwan.access.service']._liwan_require_capability(ZATCA_ENVIRONMENT_PERMISSION)
        self.env['liwan.entitlement.service']._liwan_require_external_comms()
        company = self.env.company
        if company.parent_id:
            raise ApiError(403, ZATCA_ENVIRONMENT_ROOT_ONLY, 'the ZATCA environment is set on the root company, for every branch')
        if (company.account_fiscal_country_id or company.country_id).code != SAUDI_COUNTRY_CODE:
            raise ApiError(422, 'zatca_not_applicable', 'ZATCA applies only to a Saudi company')
        establishment = self._liwan_with_branches(company)
        for member in establishment:
            self._liwan_lock_environment(member)
        current = company._liwan_zatca_runtime_mode()
        test_documents = count_test_documents(establishment)
        if current == mode:
            return {'api_mode': current, 'changed': False, 'test_documents': test_documents}
        for member in establishment:
            self._liwan_require_forward(member, mode)
        for member in establishment:
            self._liwan_require_switch_ready(member)
        self._liwan_require_test_documents_acknowledged(test_documents, acknowledged_test_documents)
        if mode == PRODUCTION_API_MODE:
            self._liwan_require_responsibility_acknowledged(acknowledged)
        # An archived branch may have missed another change of the root, and stock compares every delegated value at once.
        establishment.filtered(lambda member: not member.active)._liwan_take_root_values()
        # ``establishment`` reads archived companies as well, so base copies the environment to every branch in one write.
        establishment.browse(company.id).with_context(
            **{ZATCA_MODE_CHANGE_CONTEXT: True},
        ).write({ZATCA_MODE_FIELD: mode})
        _logger.info(
            'finance.zatca.mode_changed company=%s user=%s old=%s new=%s test_documents=%s',
            company.id, self.env.uid, current, mode, test_documents,
        )
        # The production row exists only after the acknowledgement was given: it is the record of that acknowledgement.
        action = 'zatca_production_enabled' if mode == PRODUCTION_API_MODE else 'company_written'
        audit = self.env['liwan.finance.audit.event']
        audit._liwan_log(action, company, fields_written=[ZATCA_MODE_FIELD], outcome=f'{current}>{mode}')
        if test_documents:
            audit._liwan_log('zatca_test_documents_acknowledged', company, outcome=str(test_documents))
        return {'api_mode': mode, 'changed': True, 'test_documents': test_documents}

    @api.model
    def _liwan_branch_details(self, company):
        """The part of a refusal's details that names the branch it is about; the current company goes without saying."""
        return {} if company == self.env.company else {'branch': ref(company)}

    @api.model
    def _liwan_require_forward(self, company, mode):
        if ZATCA_MODE_LADDER.index(mode) < ZATCA_MODE_LADDER.index(company._liwan_zatca_runtime_mode()):
            raise ApiError(
                422, 'zatca_mode_not_allowed',
                'a ZATCA environment only moves forward: sandbox, simulation, production; production never changes',
                details=self._liwan_branch_details(company) or None,
            )

    @api.model
    def _liwan_require_switch_ready(self, company):
        """Refuse a move to a later environment while the company profile is incomplete or a document waits.

        A document that waits (never sent, to retry, rejected or blocked) is not accepted yet and would be sent to the
        later environment: it is sent now, or returned to draft and posted after the switch, and the rejected and
        blocked ones are corrected first. ``in_flight`` counts the waiting documents that kept their chain index (ZATCA
        may have received them): after the switch stock clears the journal certificates, and onboarding again refuses a
        journal holding such a document.
        """
        self._liwan_require_company_profile(company)
        backlog = dump_zatca_backlog(company)
        waiting = {**backlog, 'in_flight': count_zatca_chain_holders(company)}
        if any(waiting.values()):
            raise ApiError(
                422, 'zatca_backlog_pending',
                'send the waiting ZATCA documents or return them to draft, and correct the rejected and blocked ones',
                details={**waiting, **self._liwan_branch_details(company)},
            )

    @api.model
    def _liwan_require_test_documents_acknowledged(self, test_documents, acknowledged):
        """The documents a test environment accepted are acknowledged by their count: a count that changed since the user saw it asks again."""
        if test_documents and acknowledged != test_documents:
            raise ApiError(
                422, 'zatca_test_documents_not_acknowledged',
                'acknowledge that the documents a test environment accepted were not reported to ZATCA and will not be sent to the new environment',
                field='acknowledge_test_documents', details={'test_documents': test_documents},
            )

    @api.model
    def _liwan_require_responsibility_acknowledged(self, acknowledged):
        if acknowledged is not True:
            raise ApiError(
                422, 'zatca_responsibility_not_acknowledged',
                'acknowledge responsibility for sending real invoices to ZATCA to enter production',
                field='acknowledge_responsibility',
            )

    @api.model
    def _liwan_onboarding_failed(self, journal, status, code, message):
        """Log the refused onboarding (nothing durable survives the rollback it raises) and refuse."""
        _logger.warning(
            'finance.zatca.onboard_failed company=%s journal=%s user=%s code=%s',
            self.env.company.id, journal.id, self.env.uid, code,
        )
        raise ApiError(status, code, message)

    @api.model
    def _liwan_find(self, model, record_id, domain):
        record = self.env[model].search(
            [('id', '=', record_id), ('company_id', '=', self.env.company.id), *domain], limit=1,
        )
        if not record:
            raise MissingError(self.env._('%(model)s %(id)s does not exist', model=model, id=record_id))
        return record

    @api.model
    def _liwan_require_company_profile(self, company):
        """The certificate request names the company: its tax number and address must be set before ZATCA is asked."""
        missing = [field for field in CSR_COMPANY_FIELDS if not company[field]]
        if missing:
            raise ApiError(
                422, 'company_profile_incomplete', 'set the tax number and the address of the company first',
                field=missing[0], details={'missing': missing, **self._liwan_branch_details(company)},
            )

    @api.model
    def _liwan_require_certificate_ended(self, journal):
        """A production journal is onboarded again only once its certificate ended (no early renewal).

        Stock replaces a valid certificate at once and restarts the invoice chain, so renewing early is never offered.
        The one exception is a certificate ZATCA itself no longer accepts (a 401 or 403 on a document of the journal):
        the customer revoked it in FATOORA, so the journal is onboarded again at once.
        """
        if journal.company_id._liwan_zatca_runtime_mode() != PRODUCTION_API_MODE or not journal._l10n_sa_ready_to_submit_einvoices():
            return
        valid_until = journal.l10n_sa_production_csid_validity
        if valid_until and valid_until > fields.Datetime.now() and not unauthorized_documents(journal):
            raise ApiError(
                422, 'zatca_certificate_still_valid',
                'the production certificate is still valid; onboard the journal again once it has expired',
                details={'valid_until': iso(valid_until)},
            )

    @api.model
    def _liwan_release_refused_documents(self, journal):
        """Free the documents ZATCA refused for their certificate so the journal can be onboarded again.

        Stock keeps the chain index of a document that got a 401 or 403, as it does for a timeout, and then refuses to
        onboard a journal holding one (``l10n_sa_edi/models/account_journal.py:114``). A refused certificate means
        ZATCA never processed the document, so the index is cleared like a definite answer does
        (``l10n_sa_edi/models/account_edi_format.py:342``), and the stored refusal is cleared as for a retry: the
        document waits again and the next send takes a new index and regenerates its XML. It runs inside the
        onboarding request, so a failed onboarding rolls it back.
        """
        refused = unauthorized_documents(journal).move_id
        if refused:
            moves = self._liwan_elevated().env['account.move'].browse(refused.ids)
            moves.write({'l10n_sa_chain_index': False})
            self._liwan_retry_zatca_document(moves)

    @api.model
    def _liwan_onboard(self, journal_id, otp):
        """Onboard one sales journal of the current company with the OTP.

        Runs the stock wizard: compliance CSID, compliance checks, production CSID. Stock stores a
        failure on the journal instead of raising, so the outcome is read back; a failure raises, which
        rolls the whole request back and keeps a previously working onboarding intact.
        """
        self.env['liwan.access.service']._liwan_require_capability('finance.zatca.manage')
        self.env['liwan.entitlement.service']._liwan_require_external_comms()
        journal = self._liwan_find('account.journal', journal_id, [('type', '=', 'sale')])
        self._liwan_lock_environment(self.env.company)
        self._liwan_require_company_profile(journal.company_id)
        self._liwan_require_certificate_ended(journal)
        elevated = self._liwan_elevated()
        self._liwan_release_refused_documents(journal)
        saved_next_index = elevated.env['account.journal'].browse(journal.id).l10n_sa_chain_sequence_id.number_next_actual
        # Stock validate uses the wizard fields and journal, so an in-memory transient keeps the OTP out of the database.
        elevated.env['l10n_sa_edi.otp.wizard'].new({'journal_id': journal.id, 'l10n_sa_otp': otp}).validate()
        if not journal._l10n_sa_ready_to_submit_einvoices():
            text = plain_text(elevated.env['account.journal'].browse(journal.id).l10n_sa_csr_errors)
            marker = STATUS_MARKER.search(text)
            if (marker and marker.group(1) != '400') or TRANSPORT_TEXT.search(text):
                self._liwan_onboarding_failed(journal, 502, 'zatca_unavailable', ONBOARDING_UNAVAILABLE)
            message = ONBOARDING_FAILED
            if EXPIRED_OTP.search(text):
                message = 'The ZATCA one-time password has expired'
            elif INVALID_OTP.search(text):
                message = 'Invalid OTP'
            self._liwan_onboarding_failed(journal, 422, 'zatca_rejected', message)
        self._liwan_continue_chain(journal, saved_next_index)
        _logger.info('finance.zatca.onboarded company=%s journal=%s user=%s', self.env.company.id, journal.id, self.env.uid)
        self.env['liwan.finance.audit.event']._liwan_log('zatca_onboarded', journal)
        return journal

    @api.model
    def _liwan_continue_chain(self, journal, saved_next_index):
        """Keep the invoice counter (ICV) of a journal that already had a chain going after it is onboarded again.

        Stock restarts the chain sequence at 1 on every onboarding of a journal that has one
        (``l10n_sa_edi/models/account_journal.py:402-412``). A journal is one EGS unit, so its counter must go on:
        stock writes the chain index into the ICV of the XML (``l10n_sa_edi/models/account_edi_xml_ubl_21_zatca.py:203``;
        the previous-invoice hash is at ``:192-196``) and finds the chain head, whose answer the next send waits for,
        by the highest index. A restart would reuse
        indexes and put the head on an old answered document, so a new unanswered one would no longer hold the next back.
        The sequence continues at the saved counter or above the head, whichever is higher: a document that ZATCA
        rejected, or one whose refused certificate was released, gave its index up after the counter had moved past it,
        so the head alone could take the counter backwards. ``saved_next_index`` is the counter before the onboarding
        (``False`` for a journal without a chain sequence, which stock creates at 1: nothing to continue).
        """
        if not saved_next_index:
            return
        elevated_journal = self._liwan_elevated().env['account.journal'].browse(journal.id)
        head = elevated_journal._l10n_sa_get_last_posted_invoice()
        elevated_journal.l10n_sa_chain_sequence_id.number_next = max(saved_next_index, head.l10n_sa_chain_index + 1)

    @api.model
    def _liwan_submit(self, move_id, retry):
        """Send one posted Saudi sale document of the current company to ZATCA now.

        ``retry`` first clears the stock error of a rejected or failed document. A document that was already sent by
        hand once is spaced and counted as a retry on either route (the first manual send is never throttled). Stock persists the
        outcome on the document (it keeps the chain index only when ZATCA may have received the document,
        and resets it on a definite answer), so the caller reads the state back and the request must
        commit even when ZATCA said no.
        """
        self.env['liwan.access.service']._liwan_require_capability('finance.zatca.submit')
        self.env['liwan.entitlement.service']._liwan_require_external_comms()
        move = self._liwan_find('account.move', move_id, [('move_type', 'in', INVOICE_MOVE_TYPES)])
        attempt(move._liwan_require_open_journal)
        if move.move_type not in SALE_MOVE_TYPES:
            raise ApiError(422, 'zatca_not_applicable', 'the document is not a ZATCA sale document')
        self._liwan_lock_environment(self.env.company)
        document = zatca_document(move)
        if move.state != 'posted' or not document:
            raise ApiError(422, 'zatca_not_applicable', 'the document is not a posted ZATCA e-invoice')
        if not move.journal_id._liwan_zatca_linked():
            raise zatca_not_onboarded(move.journal_id)
        if document.state != 'to_send':
            raise ApiError(422, 'invalid_state', 'the document was already accepted by ZATCA')
        if not retry and document.blocking_level == 'error':
            raise ApiError(422, 'invalid_state', 'ZATCA rejected the document; correct it and retry')
        # Whichever route sends it, a document already sent by hand once is a retry: spaced and counted.
        repeat = retry or bool(document.liwan_zatca_last_attempt_at)
        if repeat:
            allowed_at = retry_allowed_at(document)
            if allowed_at and fields.Datetime.now() < allowed_at:
                raise ApiError(
                    422, 'retry_too_soon', 'the document was sent too recently; retry after next_retry_at',
                    details={'next_retry_at': iso(allowed_at), 'retry_count': document.liwan_zatca_retry_count},
                )
        elevated_move = self._liwan_elevated().env['account.move'].browse(move.id)
        self._liwan_record_attempt(zatca_document(elevated_move), repeat)
        if retry:
            self._liwan_retry_zatca_document(elevated_move)
        try:
            # The move-level action is the public wrapper; the document-level processor is private in stock.
            elevated_move.action_process_edi_web_services(with_commit=False)
        except UserError as error:
            if BUSY_TEXT in str(error):
                raise ApiError(422, 'invalid_state', 'the document is being sent by another process; try again shortly') from None
            raise
        state = dump_zatca_submission(move)['state']
        log = _logger.info if state == 'accepted' else _logger.warning
        log(
            'finance.zatca.submitted company=%s move=%s user=%s retry=%s state=%s',
            self.env.company.id, move.id, self.env.uid, retry, state,
        )
        self.env['liwan.finance.audit.event']._liwan_log('zatca_submitted', move, outcome=state)
        return move

    @api.model
    def _liwan_record_attempt(self, document, repeat):
        """Stamp a manual send on the document and count it when it repeats an earlier one; a send that raises rolls this back with it."""
        values = {'liwan_zatca_last_attempt_at': fields.Datetime.now()}
        if repeat:
            values['liwan_zatca_retry_count'] = document.liwan_zatca_retry_count + 1
        document.write(values)

    def _liwan_retry_zatca_document(self, move):
        """Clear the stored failure of the ZATCA document of every move in ``move``, leaving every other EDI format of the move untouched.

        Stock's ``_retry_edi_documents_error`` writes ``error`` and ``blocking_level`` on **every** EDI document of the move
        (``account_edi/models/account_move.py:367``), so a failure of another format would vanish from the work list and its
        cron would retry it with nobody told why it had failed. The two lines of stock's ``l10n_sa_edi`` override
        (``l10n_sa_edi/models/account_move.py:338``: clear the chain head so a blocked chain can be sent again, and detach
        the attachments so the XML is regenerated) are therefore reproduced here instead of calling it: going through the
        hook would also reach that all-formats write, which is exactly what this method exists to avoid.
        """
        documents = move.edi_document_ids.filtered(lambda document: document.edi_format_id.code == ZATCA_FORMAT_CODE)
        move.filtered(lambda invoice: invoice.country_code == 'SA').write({'l10n_sa_edi_chain_head_id': False})
        move._detach_attachments()
        documents.write({'error': False, 'blocking_level': False})
