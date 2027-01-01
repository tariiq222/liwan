# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The lead forms of a website: CRM's own settings of a ``liwan.integration.site`` (spec 2027-01-01, section 9.2).

A website names its forms and each one leads to a web form intake; the lead route (``controllers/lead_intake.py``) turns
the name a request carries into the intake here. The website owns the human check and the visitor limit.
"""
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.liwan_integrations_sa.models.constants import SITE_MODEL
from odoo.addons.liwan_integrations_sa.models.errors import IntegrationRefused

SITE_FORM_MODEL = 'liwan.crm.site.form'
# `CrmSiteFormNameSchema`.
SITE_FORM_NAME = re.compile(r'[a-z][a-z0-9_-]{0,31}')
# The form of a request that names none.
DEFAULT_FORM = 'default'


def _repeated_name_message(env, diagnostics):
    # The database refuses the row before any `constrains` runs; only its detail, `... =(site_id, name) ...`, names the form.
    found = re.search(r'=\(\d+, (.*)\)', getattr(diagnostics, 'message_detail', None) or '')
    if not found:
        return env._('Two forms of this website have the same name. Give each form a different name.')
    return env._('Two forms of this website are named %(name)s. Give each form a different name.', name=found[1])


class LiwanCrmSiteForm(models.Model):
    _name = SITE_FORM_MODEL
    _description = 'CRM lead form of a website'
    _liwan_scope = 'company'
    _order = 'id'

    site_id = fields.Many2one(SITE_MODEL, required=True, ondelete='cascade')
    name = fields.Char(required=True)
    intake_id = fields.Many2one('crm.lead.intake', required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one(related='site_id.company_id', store=True, index=True)

    _site_name_unique = models.Constraint('UNIQUE(site_id, name)', _repeated_name_message)

    @api.constrains('site_id', 'name', 'intake_id')
    def _check_form(self):
        for form in self:
            if not SITE_FORM_NAME.fullmatch(form.name or ''):
                raise ValidationError(self.env._(
                    'A form name is 1 to 32 lowercase English letters, digits, hyphens and underscores, and starts with a letter.',
                ))
            if form.intake_id.mode != 'web_form' or form.intake_id.company_id != form.site_id.company_id:
                raise ValidationError(self.env._('A form of a website leads to a web form intake of the website\'s company.'))


class LiwanIntegrationSite(models.Model):
    _inherit = SITE_MODEL

    crm_form_ids = fields.One2many(SITE_FORM_MODEL, 'site_id')

    def _liwan_crm_form_intake(self, name):
        """The active web form intake behind the site's form ``name`` (as the request sent it), or the single refusal.

        One search on every path: a name no form can have, a name the site lacks, a form of another site, an archived intake
        and one of another mode or company all find nothing at the same cost.
        """
        self.ensure_one()
        known = name if isinstance(name, str) and SITE_FORM_NAME.fullmatch(name) else ''
        form = self.env[SITE_FORM_MODEL].search_fetch([
            ('site_id', '=', self.id), ('name', '=', known), ('intake_id.company_id', '=', self.company_id.id),
            ('intake_id.mode', '=', 'web_form'), ('intake_id.active', '=', True),
        ], ['intake_id'], limit=1)
        if not form:
            raise IntegrationRefused()
        return form.intake_id
