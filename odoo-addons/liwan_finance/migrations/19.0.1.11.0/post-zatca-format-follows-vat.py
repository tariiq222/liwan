# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)
ZATCA_FORMAT = 'l10n_sa_edi.edi_sa_zatca'


def migrate(cr, version):
    """Take the ZATCA format off the sale journals of the establishments that are not registered for VAT.

    Before this version stock linked the format to every Saudi sale journal, so a company that is not registered
    could post no invoice and no credit note. From this version the link follows the registration
    (``account.edi.format._is_compatible_with_journal``); stock's own compute applies it to the journals that exist,
    and the format stays on a journal that issued ZATCA documents, whose credit notes are still sent.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    zatca = env.ref(ZATCA_FORMAT)
    journals = env['account.journal'].with_context(active_test=False).search([
        ('edi_format_ids', 'in', zatca.ids), ('company_id.liwan_establishment_vat_registered', '=', False),
    ])
    journals._compute_edi_format_ids()
    env.flush_all()
    kept = journals.filtered(lambda journal: zatca in journal.edi_format_ids)
    _logger.info(
        'liwan_finance: ZATCA format removed from %d journals of unregistered establishments, kept on %d that issued ZATCA documents',
        len(journals - kept), len(kept),
    )
