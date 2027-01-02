# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .common import dump_day, dump_ref
from .zatca import TEST_LINK, dump_zatca_readiness
from odoo.addons.liwan_finance.models.setup_service import (
    EXCHANGE_FIELDS,
    exchange_record,
)
from odoo.addons.liwan_finance.models.zatca_runtime import test_documents_allowed

IDENTITY_FIELDS = ('vat', 'company_registry', 'street', 'city', 'state', 'country')
ADDRESS_FIELDS = ('street', 'city', 'state', 'country')
JOURNAL_TYPES = ('sale', 'purchase', 'bank', 'cash')
LOCK_DATE_FIELDS = (
    'fiscalyear_lock_date', 'tax_lock_date', 'sale_lock_date', 'purchase_lock_date', 'hard_lock_date',
)
STANDARD_VAT_RATE = 15


def _dump_chart(company):
    env = company.env
    return {
        'loaded': bool(company.chart_template),
        'template': company.chart_template or None,
        'accounts_count': env['account.account'].search_count([('company_ids', 'parent_of', company.ids)]),
    }


def _dump_company(company):
    values = {
        'vat': company.vat or '',
        'company_registry': company.company_registry or '',
        'street': company.street or '',
        'city': company.city or '',
        'state': dump_ref(company.state_id),
        'country': dump_ref(company.country_id),
    }
    return {
        'name': company.name,
        **values,
        'vat_registered': company._liwan_vat_registered(),
        'currency': company.currency_id.name,
        'missing_fields': [field for field in IDENTITY_FIELDS if not values[field]],
    }


def _dump_fiscal(company):
    return {
        'fiscalyear_last_day': company.fiscalyear_last_day,
        'fiscalyear_last_month': int(company.fiscalyear_last_month),
        **{field: dump_day(company[field]) for field in LOCK_DATE_FIELDS},
        'transfer_account': dump_ref(company.transfer_account_id),
        **{field.removesuffix('_id'): dump_ref(exchange_record(company, field)) for field in EXCHANGE_FIELDS},
    }


def _dump_journals(company):
    counts = {journal_type: 0 for journal_type in JOURNAL_TYPES}
    for journal_type, count in company.env['account.journal']._read_group(
        [('company_id', '=', company.id), ('type', 'in', JOURNAL_TYPES)], ['type'], ['__count'],
    ):
        counts[journal_type] = count
    return counts


def _dump_taxes(company):
    """The taxes ``company`` can book with: its own and, in a branch, those of the chart it shares with its ancestors."""
    Tax = company.env['account.tax']
    domain = Tax._check_company_domain(company)
    return {
        'sale_count': Tax.search_count([*domain, ('type_tax_use', '=', 'sale')]),
        'purchase_count': Tax.search_count([*domain, ('type_tax_use', '=', 'purchase')]),
        'vat_15_present': bool(Tax.search_count([
            *domain, ('type_tax_use', '=', 'sale'), ('amount_type', '=', 'percent'),
            ('amount', '=', STANDARD_VAT_RATE),
        ])),
    }


def setup_blockers(setup):
    """Stable codes of what still stops this company from invoicing, in the order a user fixes them.

    The VAT number and the ZATCA link are duties of an establishment registered for VAT only."""
    vat_registered = setup['company']['vat_registered']
    missing = set(setup['company']['missing_fields'])
    blockers = []
    if not setup['taxes']['vat_15_present']:
        blockers.append('vat_15_tax_missing')
    if vat_registered and 'vat' in missing:
        blockers.append('company_vat_missing')
    if 'company_registry' in missing:
        blockers.append('company_registry_missing')
    if missing & set(ADDRESS_FIELDS):
        blockers.append('company_address_incomplete')
    zatca = setup['zatca']
    if vat_registered and not zatca['onboarded']:
        test_link = any(row['state'] == TEST_LINK for row in zatca['journals'])
        blockers.append('zatca_test_environment' if test_link else 'zatca_not_onboarded')
    return blockers


def setup_warnings():
    """Stable codes of what the user has to know although nothing is blocked."""
    return ['zatca_test_documents_allowed'] if test_documents_allowed() else []


def dump_setup(company):
    setup = {
        'chart': _dump_chart(company),
        'company': _dump_company(company),
        'fiscal': _dump_fiscal(company),
        'journals': _dump_journals(company),
        'taxes': _dump_taxes(company),
        'zatca': dump_zatca_readiness(company),
    }
    blockers = setup_blockers(setup)
    return {**setup, 'ready': not blockers, 'blockers': blockers, 'warnings': setup_warnings()}
