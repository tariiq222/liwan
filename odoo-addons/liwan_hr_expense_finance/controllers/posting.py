# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/hr/expenses: book, preview and pay an approved claim; issue, take back and close a custody."""
from odoo import http

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_finance.controllers.write_support import company_records
from odoo.addons.liwan_hr.controllers.expenses.claims import find_claim
from odoo.addons.liwan_hr.controllers.expenses.custody import find_custody
from odoo.addons.liwan_hr.serializers.expenses.claim import dump_claim
from odoo.addons.liwan_hr.serializers.expenses.custody import dump_custody
from odoo.addons.liwan_hr.serializers.warnings.warning import parse_revision_only
from odoo.addons.liwan_hr_expense_finance.serializers.posting import (
    dump_posting_preview,
    parse_booking,
    parse_return,
)

CLAIMS = '/api/v1/hr/expenses/claims/<int:claim_id>'
CUSTODY = '/api/v1/hr/expenses/custody/<int:custody_id>'
CLAIM_FEATURES = ('hr.enabled', 'hr.expenses', 'finance.enabled')
CUSTODY_FEATURES = ('hr.enabled', 'hr.expenses', 'hr.custody', 'finance.enabled')
POST = ('hr.expenses.post', 'finance.entries.post')
PAY = ('hr.expenses.post', 'finance.payments.post')
ISSUE = ('hr.custody.manage', 'finance.payments.post')


def journal_of(journal_id, company):
    return company_records('account.journal', [journal_id], 'journal_id', [('company_id', '=', company.id)])


class HrExpensePostingController(http.Controller):

    @http.route(f'{CLAIMS}/posting-preview', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(*CLAIM_FEATURES, operation='read')
    @requires_capability(*POST, match='all')
    def get_posting_preview(self, claim_id, **_):
        claim = find_claim(claim_id)
        claim._liwan_require_other_than_claimant()
        return dump_posting_preview(claim, *claim._liwan_preview())

    @http.route(f'{CLAIMS}/post', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*CLAIM_FEATURES, operation='write')
    @requires_capability(*POST, match='all')
    def post_claim(self, claim_id, **payload):
        revision = parse_revision_only(payload)
        claim = find_claim(claim_id)
        claim.action_post(revision)
        return dump_claim(claim)

    @http.route(f'{CLAIMS}/payment', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*CLAIM_FEATURES, operation='write')
    @requires_capability(*PAY, match='all')
    def pay_claim(self, claim_id, **payload):
        revision, journal_id, day = parse_booking(payload)
        claim = find_claim(claim_id)
        claim.action_pay(revision, journal_of(journal_id, claim.company_id), day)
        return dump_claim(claim)

    @http.route(f'{CUSTODY}/issue', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*CUSTODY_FEATURES, operation='write')
    @requires_capability(*ISSUE, match='all')
    def issue_custody(self, custody_id, **payload):
        revision, journal_id, day = parse_booking(payload)
        custody = find_custody(custody_id)
        custody.action_issue(revision, journal_of(journal_id, custody.company_id), day)
        return dump_custody(custody)

    @http.route(f'{CUSTODY}/returns', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*CUSTODY_FEATURES, operation='write')
    @requires_capability(*ISSUE, match='all')
    def return_custody(self, custody_id, **payload):
        revision, journal_id, day, amount, note = parse_return(payload)
        custody = find_custody(custody_id)
        custody.action_return(revision, journal_of(journal_id, custody.company_id), day, amount, note)
        return dump_custody(custody)

    @http.route(f'{CUSTODY}/close', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*CUSTODY_FEATURES, operation='write')
    @requires_capability('hr.custody.manage')
    def close_custody(self, custody_id, **payload):
        return dump_custody(find_custody(custody_id).action_close(parse_revision_only(payload)))
