# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Read-only ZATCA e-invoicing readiness and submission state, derived from stock ``l10n_sa_edi`` data.

States, booleans and short ZATCA validation messages only: the private key, the CSR, the CSIDs and
their secrets, and raw ZATCA responses, are never read into these shapes.
"""
import html
import re
from collections import Counter
from datetime import timedelta

from odoo import fields

from odoo.addons.liwan_api.serializers.common import iso, ref

MAX_ITEMS = 20
# Seconds a manual retry must wait after the previous manual attempt, indexed by the retries already made; the last value is the cap.
# The first retry follows a transient failure soon (30 s); each further one backs off (2, 5, 15 minutes) so repeated presses
# cannot hammer the ZATCA gateway, and one hour keeps the button usable for a long outage.
RETRY_SPACING_SECONDS = (30, 120, 300, 900, 3600)
MAX_TEXT = 500
# What the client sees instead of raw stock or ZATCA text for the failures that carry no ZATCA rule code.
UNAVAILABLE_MESSAGE = 'ZATCA could not be reached or answered unexpectedly; retry later'
UNAUTHORIZED_MESSAGE = 'ZATCA refused the journal certificate (expired or revoked); onboard the journal again'
BLOCKED_MESSAGE = 'The invoice could not be processed here; check the journal onboarding and the invoice data'
UNAUTHORIZED_STATUSES = frozenset({'401', '403'})
MAX_LOCAL_TEXT = 200
STATUS_MARKER = re.compile(r'\[(\d{3})\]')
ZATCA_FORMAT_CODE = 'sa_zatca'
# The environments whose accepted documents are test data: ZATCA never received them as real invoices.
TEST_ENVIRONMENTS = ('sandbox', 'preprod')
# The state of a journal whose certificate is of a test environment that does not count as a link here.
TEST_LINK = 'test_link'
EXPIRY_WARNING_DAYS = (1, 7, 30)
REPORTING_WARNING_HOURS = 12
# Stock logs one alert box per submission in the chatter; its warning lines read "<b>CODE</b> : message".
ALERT = re.compile(r"class=[\"']alert alert-(\w+)")
CODED_LINE = re.compile(r'^(?:\[\d+\]\s*)?([A-Z][A-Za-z0-9-]*-[A-Za-z0-9-]+)\s*:\s*(.+)$')
WARNING_LINE = re.compile(r'<b>([^<]+)</b>\s*:\s*([^<]+)')


def plain_text(value):
    """Visible text of a stock HTML message, truncated; tags are dropped and entities decoded."""
    text = html.unescape(re.sub(r'<[^>]+>', '', value or '')).strip()
    return text[:MAX_TEXT]


def _html_lines(value):
    pieces = re.split(r'<br\s*/?>|</p>|</li>|\n', value or '')
    return [line for line in (plain_text(piece) for piece in pieces) if line]


def _coded_message(line):
    match = CODED_LINE.match(line)
    return {'code': match.group(1), 'message': match.group(2)[:MAX_TEXT]} if match else {'code': None, 'message': line}


def _journal_state(journal):
    if journal._liwan_zatca_linked():
        return 'onboarded'
    if journal._liwan_zatca_test_link():
        return TEST_LINK
    return 'compliance_checked' if journal.l10n_sa_compliance_checks_passed else 'not_started'


def expiry_warning_days(expiry):
    """The smallest warning threshold (30, 7 or 1 day, or 0 once expired) that the certificate ``expiry`` has reached, or None."""
    remaining = expiry - fields.Datetime.now()
    if remaining <= timedelta():
        return 0
    return next((days for days in EXPIRY_WARNING_DAYS if remaining <= timedelta(days=days)), None)


def unauthorized_documents(journal):
    """The waiting ZATCA documents of ``journal`` that ZATCA refused with 401 or 403: proof that the journal certificate is no longer accepted."""
    documents = journal.env['account.edi.document'].search([
        *waiting_domain(journal.company_id), ('move_id.journal_id', '=', journal.id), ('blocking_level', '=', 'warning'),
    ])
    return documents.filtered(lambda document: _classify(document)[0] == 'unauthorized')


def dump_zatca_journal(journal):
    state = _journal_state(journal)
    expiry = journal.l10n_sa_production_csid_validity if state == 'onboarded' else None
    warning = expiry_warning_days(expiry) if expiry else None
    # An onboarded journal is onboarded again only when its certificate ended or ZATCA no longer accepts it.
    renewable = state == 'onboarded' and (warning == 0 or bool(unauthorized_documents(journal)))
    return {
        'journal': {'id': journal.id, 'name': journal.name},
        'onboarded': state == 'onboarded',
        'state': state,
        'expires_at': iso(expiry),
        'expiry_warning_days': warning,
        'renewable': renewable,
    }


def dump_zatca_readiness(company):
    journals = company.env['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'sale')])
    rows = [dump_zatca_journal(journal) for journal in journals]
    private_key_present = bool(company.l10n_sa_private_key_id)
    return {
        'api_mode': company.l10n_sa_api_mode,
        'private_key_present': private_key_present,
        'journals': rows,
        'onboarded': private_key_present and bool(rows) and all(row['onboarded'] for row in rows),
    }


def waiting_domain(company):
    """The domain of the posted ZATCA documents of ``company`` that ZATCA has not accepted yet."""
    return [
        ('move_id.company_id', '=', company.id), ('move_id.state', '=', 'posted'),
        ('edi_format_id.code', '=', ZATCA_FORMAT_CODE), ('state', '=', 'to_send'),
    ]


def dump_zatca_backlog(company):
    """Counts of the posted ZATCA documents of ``company`` still waiting, read in the caller's environment.

    ``to_send`` has no blocking level yet; ``retry`` is blocked with a warning or info level (no verdict, the cron tries
    again); ``rejected`` and ``blocked`` are the two kinds of error-level documents, told apart by the same
    classification as a single submission.
    """
    waiting = waiting_domain(company)
    documents = company.env['account.edi.document']
    by_level = dict(documents._read_group(waiting, groupby=['blocking_level'], aggregates=['__count']))
    errors = documents.search([*waiting, ('blocking_level', '=', 'error')])
    kinds = Counter(_classify(document)[0] for document in errors)
    return {
        'to_send': by_level.get(False, 0), 'retry': by_level.get('warning', 0) + by_level.get('info', 0),
        'rejected': kinds['rejected'], 'blocked': kinds['blocked'],
    }


def count_zatca_chain_holders(company):
    """The waiting ZATCA documents of ``company`` that kept their chain index: ZATCA may already have them."""
    return company.env['account.edi.document'].search_count([*waiting_domain(company), ('move_id.l10n_sa_chain_index', '!=', 0)])


def count_test_documents(companies):
    """The ZATCA documents of ``companies`` that a test environment (sandbox or simulation) accepted.

    They stay accepted and are never sent to a later environment, so a forward switch asks the user to acknowledge them.
    """
    return companies.env['account.edi.document'].search_count([
        ('move_id.company_id', 'in', companies.ids), ('edi_format_id.code', '=', ZATCA_FORMAT_CODE),
        ('state', '=', 'sent'), ('liwan_zatca_environment', 'in', TEST_ENVIRONMENTS),
    ])


def is_sendable_document(document, company):
    """Whether ``document`` may be sent now: only to the environment it was created in, and never without that stamp."""
    return bool(document.liwan_zatca_environment) and document.liwan_zatca_environment == company._liwan_zatca_runtime_mode()


def is_other_environment_invoice(move):
    """Whether ``move`` carries a ZATCA document of another environment than its company is in now.

    ZATCA never received such an invoice as a real one, so a credit or debit note of it would be reported against an
    invoice the authority does not know: no note of it is made.
    """
    document = zatca_document(move)
    return bool(document) and not is_sendable_document(document, move.company_id)


def dump_zatca_overdue_reporting(company):
    cutoff = fields.Datetime.now() - timedelta(hours=REPORTING_WARNING_HOURS)
    # Stock ``_l10n_sa_is_simplified``: the commercial partner of the customer is a person (not ``is_company``).
    # ``commercial_partner_id`` is stored, so one count replaces loading every waiting document.
    return company.env['account.edi.document'].search_count([
        *waiting_domain(company), ('move_id.l10n_sa_confirmation_datetime', '<', cutoff),
        ('move_id.partner_id.commercial_partner_id.is_company', '=', False),
    ])


def zatca_state(document):
    """The submission state of one ZATCA EDI document (see ``dump_zatca_submission``)."""
    return _classify(document)[0]


def zatca_document(move):
    return move.edi_document_ids.filtered(lambda document: document.edi_format_id.code == ZATCA_FORMAT_CODE)[:1]


def retry_allowed_at(document):
    """When the next manual retry of ``document`` may run (naive UTC), or None while no manual attempt was made."""
    last = document.liwan_zatca_last_attempt_at
    if not last:
        return None
    spacing = RETRY_SPACING_SECONDS[min(document.liwan_zatca_retry_count, len(RETRY_SPACING_SECONDS) - 1)]
    return last + timedelta(seconds=spacing)


def waits_in_test_environment(move):
    """Whether ``move`` took a chain index in a test environment, stamped on its document, and has no answer yet. Its journal
    is not read: only whether such a document is final depends on that (``is_dead_test_document``)."""
    document = zatca_document(move)
    return bool(move.l10n_sa_chain_index) and document.state == 'to_send' and document.liwan_zatca_environment in TEST_ENVIRONMENTS


def is_dead_test_document(move):
    """Whether ``move`` waits for an answer that never comes: it waits in a test environment, and its journal's test link no
    longer counts here (``account.journal._liwan_zatca_test_link``), so it is not sent again. A production document, or one
    without a stamp, is never one."""
    return waits_in_test_environment(move) and move.journal_id._liwan_zatca_test_link()


def zatca_content_final(move):
    """Whether a ZATCA document makes the content of ``move`` final: it carries a document **and** a chain index.

    Stock assigns ``l10n_sa_chain_index`` on the first submission and keeps it on acceptance and on a submission that
    timed out or was never answered, where the document waits in ``to_send`` (``l10n_sa_edi/models/account_edi_format.py``);
    a definite answer that is not an acceptance clears it. A document still waiting after a timeout may therefore have
    reached ZATCA under that index, so its content cannot change: stock hides its own reset button for exactly that
    case (``l10n_sa_edi/models/account_move.py:175``), in every api mode. The one exception is ``is_dead_test_document``.
    """
    return bool(move.l10n_sa_chain_index) and bool(zatca_document(move)) and not is_dead_test_document(move)


def _local_message(lines):
    """Stock's own short text of a local failure; anything that looks like a dumped response is replaced."""
    text = ' '.join(lines)[:MAX_LOCAL_TEXT]
    return text if text and '{' not in text and '}' not in text else BLOCKED_MESSAGE


def _classify(document):
    """``(state, errors)`` of a ZATCA EDI document, from what stock stored on it.

    Stock stores, with ``blocking_level`` ``error``: a ZATCA rejection (coded validation lines) or a failure
    that never reached a verdict (signing, certificate, chain-head block, undecodable answer) and with
    ``warning``: ZATCA answering with warnings only, a non-400 HTTP status (``[401]``...) or no answer at all.
    """
    if document.state == 'sent':
        return 'accepted', []
    if document.state != 'to_send':
        return 'not_applicable', []
    level = document.blocking_level
    if not level:
        return 'pending', []
    lines = _html_lines(document.error)
    marker = STATUS_MARKER.search(plain_text(document.error))
    status = marker.group(1) if marker else None
    verdict = status is None or status == '400' or status.startswith('2')  # other statuses carry a raw body
    coded = [m for m in map(_coded_message, lines) if m['code']][:MAX_ITEMS] if verdict else []
    if level == 'error':
        return ('rejected', coded) if coded else ('blocked', [{'code': None, 'message': _local_message(lines)}])
    if coded:
        return 'retry', coded
    if status in UNAUTHORIZED_STATUSES:
        return 'unauthorized', [{'code': None, 'message': UNAUTHORIZED_MESSAGE}]
    return 'retry', [{'code': None, 'message': UNAVAILABLE_MESSAGE}]


def _chatter_warnings(move):
    """The warning lines ZATCA attached to the acceptance, from the newest alert box in the chatter.

    Stock keeps them nowhere else. The alert class (not its translated title) identifies the box; the sanitizer drops its ``role``.
    """
    for message in move.message_ids:
        body = message.body or ''
        alert = ALERT.search(body)
        if alert:
            if alert.group(1) != 'warning':
                return []
            return [
                {'code': html.unescape(code).strip(), 'message': html.unescape(text).strip()[:MAX_TEXT]}
                for code, text in WARNING_LINE.findall(body)
            ][:MAX_ITEMS]
    return []


def dump_zatca_submission(move):
    """Where a document stands with ZATCA.

    ``not_applicable``, ``pending``, ``accepted`` (with ``warnings``), ``rejected`` (ZATCA's validation
    errors), ``retry`` (no verdict yet: ZATCA unreachable, 5xx, or warnings only; a retry is safe, and stock
    keeps the chain index only when ZATCA may have received the document), ``blocked`` (a local failure
    before any verdict) and ``unauthorized`` (ZATCA refused the journal certificate: onboard again).
    ``mode`` is ``clearance`` for a standard (B2B) invoice and ``reporting`` for a simplified (B2C) one.
    ``retry_count`` counts the manual retries, ``last_attempt_at`` is the last manual send and ``next_retry_at`` is when a
    retry is next allowed (``null`` before any manual send and once the document is final). ``environment`` is the ZATCA
    environment the document was created in (``sandbox``, ``preprod`` or ``prod``; ``null`` without a ZATCA document):
    a document of a test environment is a test document and is never sent to another environment.
    """
    document = zatca_document(move)
    state, errors = _classify(document) if document else ('not_applicable', [])
    waiting = state not in ('not_applicable', 'accepted')
    return {
        'state': state,
        'mode': ('reporting' if move._l10n_sa_is_simplified() else 'clearance') if state != 'not_applicable' else None,
        'errors': errors,
        'warnings': _chatter_warnings(move) if state == 'accepted' else [],
        'qr_present': bool(move.l10n_sa_qr_code_str),
        'retry_count': document.liwan_zatca_retry_count if document else 0,
        'last_attempt_at': iso(document.liwan_zatca_last_attempt_at) if document else None,
        'next_retry_at': iso(retry_allowed_at(document)) if document and waiting else None,
        'environment': document.liwan_zatca_environment or None,
    }


def dump_zatca_waiting_document(document):
    """One document that ZATCA has not accepted: the invoice it belongs to and where it stands."""
    move = document.move_id
    return {
        'invoice': {'id': move.id, 'name': move.name},
        'partner': ref(move.partner_id),
        'date': move.invoice_date.isoformat() if move.invoice_date else None,
        'amount_total': move.amount_total,
        'move_type': move.move_type,
        'submission': dump_zatca_submission(move),
    }
