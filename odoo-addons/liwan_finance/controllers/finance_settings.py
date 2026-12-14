# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from .common import require_any_capability, require_capability
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_feature,
)
from odoo.addons.liwan_finance.models.finance_settings import SETUP_MANAGE, SETUP_READ
from odoo.addons.liwan_finance.serializers.settings import (
    dump_presets,
    dump_sections,
    dump_settings,
    parse_settings_patch,
)

# Every manage right of Finance implies its read right, so the readers are the holders of any finance read capability
# (``tests/test_finance_settings.py`` keeps this list equal to the read keys of ``FINANCE_PERMISSIONS``).
FINANCE_READ_CAPABILITIES = (
    'finance.accounts.read', 'finance.analytic.read', 'finance.assets.read', 'finance.audit.read', 'finance.bank.read',
    'finance.budgets.read', 'finance.closing.read', 'finance.entries.read', 'finance.invoices.read',
    'finance.journals.read', 'finance.partners.read', 'finance.payment_terms.read', 'finance.payments.read',
    'finance.reports.read', 'finance.setup.read', 'finance.statements.read', 'finance.taxes.read',
    'finance.zakat.read', 'finance.zatca.read',
)


def _require_held_here(capability):
    """The route gate also admits a grant held in a branch below, but these settings are the working company's own."""
    if not request.env['liwan.finance.settings']._liwan_holds(capability):
        raise ApiError(403, 'forbidden', f'{capability} is required in the company it acts on')


def dump_current():
    settings = request.env['liwan.finance.settings']
    modules, statement_locked_lines, revision = settings._liwan_snapshot()
    return dump_settings(modules, statement_locked_lines, revision, settings._liwan_can_manage())


class FinanceSettingsController(http.Controller):

    @http.route('/api/v1/finance/sections', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def read_sections(self, **_):
        """Which optional sections are open: the navigation of every finance reader follows it, while the settings
        (``GET /settings``) are for the holders of ``finance.setup.read``."""
        require_any_capability(FINANCE_READ_CAPABILITIES)
        return dump_sections(request.env['liwan.finance.settings']._liwan_modules())

    @http.route('/api/v1/finance/settings', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def read_settings(self, **_):
        require_capability(SETUP_READ)
        _require_held_here(SETUP_READ)
        return dump_current()

    @http.route('/api/v1/finance/settings', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def write_settings(self, **payload):
        require_capability(SETUP_MANAGE)
        _require_held_here(SETUP_MANAGE)
        revision, modules, statement_locked_lines = parse_settings_patch(payload)
        request.env['liwan.finance.settings']._liwan_current()._liwan_apply(revision, modules, statement_locked_lines)
        return dump_current()

    @http.route('/api/v1/finance/settings/presets', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def read_presets(self, **_):
        """The sector presets: structured values the caller applies with an ordinary ``PATCH /settings``."""
        require_capability(SETUP_MANAGE)
        _require_held_here(SETUP_MANAGE)
        return dump_presets(request.env['liwan.finance.settings']._liwan_modules())
