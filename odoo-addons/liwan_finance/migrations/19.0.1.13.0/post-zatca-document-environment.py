# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from collections import defaultdict

from odoo import SUPERUSER_ID, api
from odoo.exceptions import UserError

from odoo.addons.liwan_finance.models.res_company import (
    ZATCA_MODE_FIELD,
    ZATCA_MODE_LADDER,
)
from odoo.addons.liwan_finance.serializers.zatca import ZATCA_FORMAT_CODE

_logger = logging.getLogger(__name__)
FIRST_ENVIRONMENT = ZATCA_MODE_LADDER[0]
SWITCH_ACTIONS = ('company_written', 'zatca_production_enabled')


def _switches(company):
    """The environment changes of ``company`` in order, from the audit rows its switch wrote: ``[(row, old, new)]``.

    ``fields_written`` is the mode field and ``outcome`` is ``<old>><new>`` (``models/zatca_service.py``). A trail that
    does not chain (a row starting elsewhere than the previous one ended), names an unknown environment, or does not
    end at the mode the company holds now explains nothing about the past, so it stops the upgrade.
    """
    rows = company.env['liwan.finance.audit.event'].search([
        ('company_id', '=', company.id), ('action', 'in', SWITCH_ACTIONS), ('fields_written', '=', ZATCA_MODE_FIELD),
    ], order='id')
    switches = []
    for row in rows:
        old, _separator, new = (row.outcome or '').partition('>')
        if old not in ZATCA_MODE_LADDER or new not in ZATCA_MODE_LADDER or (switches and switches[-1][2] != old):
            raise UserError(
                f'liwan_finance: the ZATCA environment trail of company {company.display_name} (id {company.id}) is broken at '
                f'audit row {row.id} ({row.outcome!r}); set the environment of its ZATCA documents by hand before upgrading',
            )
        switches.append((row, old, new))
    if not switches or switches[-1][2] != company.l10n_sa_api_mode:
        raise UserError(
            f'liwan_finance: the audit trail does not explain the ZATCA environment {company.l10n_sa_api_mode!r} of company '
            f'{company.display_name} (id {company.id}); set the environment of its ZATCA documents by hand before upgrading',
        )
    return switches


def _environment_at(switches, created):
    """The environment in force when a document was created: the one before the first switch after it, else the last one."""
    environment = switches[0][1]
    for row, _old, new in switches:
        if row.create_date > created:
            break
        environment = new
    return environment


def migrate(cr, version):
    """Stamp the ZATCA documents that predate the environment marker with the environment they were created in.

    A document is only ever sent to the environment it was created in (``account.edi.document.liwan_zatca_environment``).
    A company still in the sandbox never left it, so all its documents are sandbox ones. A company that moved on took
    each document in the environment in force at the document's creation, read from the switch audit rows; a company
    whose trail does not explain its mode stops the upgrade and names the company. Only empty stamps are filled, so a
    second run changes nothing.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    documents = env['account.edi.document'].search([
        ('edi_format_id.code', '=', ZATCA_FORMAT_CODE), ('liwan_zatca_environment', '=', False),
    ])
    by_environment = defaultdict(lambda: env['account.edi.document'])
    for company in documents.move_id.company_id:
        company_documents = documents.filtered(lambda document: document.move_id.company_id == company)
        switches = None if company.l10n_sa_api_mode == FIRST_ENVIRONMENT else _switches(company)
        for document in company_documents:
            environment = FIRST_ENVIRONMENT if switches is None else _environment_at(switches, document.create_date)
            by_environment[environment] |= document
    for environment, stamped in by_environment.items():
        stamped.write({'liwan_zatca_environment': environment})
    env.flush_all()
    _logger.info(
        'liwan_finance: stamped the environment on %d ZATCA documents (%s)', len(documents),
        ', '.join(f'{environment}: {len(stamped)}' for environment, stamped in sorted(by_environment.items())) or 'none',
    )
