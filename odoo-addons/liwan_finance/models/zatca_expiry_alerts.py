# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The daily bell row that tells a company's ZATCA managers a production certificate is about to expire."""
import logging
from datetime import timedelta

from odoo import api, models

from .notification_types import CERTIFICATE_EXPIRING, JOURNAL_MODEL
from .res_company import PRODUCTION_API_MODE
from odoo.addons.liwan_finance.serializers.zatca import expiry_warning_days

_logger = logging.getLogger(__name__)

MANAGE_KEY = 'finance.zatca.manage'
RIYADH_OFFSET = timedelta(hours=3)


class LiwanFinanceZatcaExpiryAlerts(models.AbstractModel):
    _name = 'liwan.finance.zatca.expiry'
    _description = 'LiwanOS finance ZATCA certificate expiry alerts'

    @api.model
    def _liwan_run_expiry_alerts(self):
        """Tell each production company's ZATCA managers about sales journals whose certificate is near its end.

        Runs as the cron superuser, company by company. A journal alerts at 30, 7 and 1 day before the end and once it
        ended: the key carries the certificate's end date and the threshold, so each threshold speaks once per
        certificate and again after the journal is onboarded anew. A failing company is rolled back and logged; the
        others still run. Renewal itself stays the manager's action (the journal onboarding with a new OTP).
        """
        companies = self.env['res.company'].search([('l10n_sa_api_mode', '=', PRODUCTION_API_MODE)])
        for company in companies:
            try:
                with self.env.cr.savepoint():
                    self.with_company(company)._liwan_alert_company(company)
            except Exception:
                _logger.exception('finance ZATCA certificate expiry alerts failed for company %s', company.id)

    @api.model
    def _liwan_alert_company(self, company):
        expiring = []
        for journal in self.env['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'sale')]):
            if not journal._l10n_sa_ready_to_submit_einvoices() or not journal.l10n_sa_production_csid_validity:
                continue
            threshold = expiry_warning_days(journal.l10n_sa_production_csid_validity)
            if threshold is not None:
                expiring.append((journal, threshold))
        if not expiring:
            return
        recipients = self.env['liwan.access.service']._liwan_users_with_capability(company, MANAGE_KEY)
        service = self.env['liwan.notify.service']
        for journal, threshold in expiring:
            for user in recipients:
                partner = user.partner_id
                service._liwan_deliver(
                    JOURNAL_MODEL, journal.id, CERTIFICATE_EXPIRING, partner,
                    self._liwan_alert_text(partner, threshold, journal.l10n_sa_production_csid_validity),
                    key=f'{CERTIFICATE_EXPIRING}:{journal.id}:{journal.l10n_sa_production_csid_validity}:{threshold}:{partner.id}',
                    values={'subject': journal.name},
                )

    @api.model
    def _liwan_alert_text(self, partner, threshold, valid_until):
        env = self.with_context(lang=partner.lang).env
        if threshold:
            return env._(
                'The ZATCA production certificate expires on %(date)s (Riyadh time). Prepare a production OTP from the FATOORA '
                'portal and onboard the journal again once it has expired; early renewal is not available.',
                date=(valid_until + RIYADH_OFFSET).strftime('%Y-%m-%d %H:%M'),
            )
        return env._(
            'The ZATCA production certificate has expired. Prepare a production OTP from the FATOORA portal and onboard the '
            'journal again now to keep sending invoices.',
        )
