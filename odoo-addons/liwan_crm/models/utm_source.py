# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

CODE_FORMAT = re.compile(r'[a-z][a-z0-9_]{0,39}')

# Stock sources that suit no Saudi business, by xml id and stock name; the others (Facebook, X, LinkedIn,
# Referral) stay.
STOCK_SOURCES = {
    'utm_source_search_engine': 'Search engine',
    'utm_source_mailing': 'Lead Recall',
    'utm_source_newsletter': 'Newsletter',
    'utm_source_monster': 'Monster',
    'utm_source_glassdoor': 'Glassdoor',
    'utm_source_craigslist': 'Craigslist',
}
# The Arabic starter set, by xml id. UTM keeps names unique and untranslated, so they are plain Arabic.
STARTER_SOURCES = {
    'source_whatsapp': 'واتساب',
    'source_phone': 'اتصال هاتفي',
    'source_website': 'الموقع الإلكتروني',
    'source_walk_in': 'زيارة للفرع',
    'source_customer_referral': 'توصية من عميل',
    'source_instagram': 'إنستغرام',
    'source_snapchat': 'سناب شات',
}
# The stable code of each starter source: what an integration names a source by, whatever the tenant calls it.
STARTER_CODES = {
    'source_whatsapp': 'whatsapp',
    'source_phone': 'phone',
    'source_website': 'website',
    'source_walk_in': 'walk_in',
    'source_customer_referral': 'customer_referral',
    'source_instagram': 'instagram',
    'source_snapchat': 'snapchat',
}


class UtmSource(models.Model):
    _inherit = 'utm.source'

    # Stock sources cannot be archived; opportunities keep a source the settings page retired.
    active = fields.Boolean(default=True)
    # What an integration names the source by; empty for a source nothing refers to. Never shown or edited by a tenant.
    code = fields.Char(copy=False)

    _liwan_code_unique = models.Constraint('UNIQUE(code)', 'a source code is unique')

    @api.constrains('code')
    def _check_code(self):
        for source in self:
            if source.code and not CODE_FORMAT.fullmatch(source.code):
                raise ValidationError(self.env._('A source code is lower-case letters, digits and underscores.'))

    @api.model
    def _liwan_seed_sources(self):
        """Seed the Arabic starter sources and, once, archive the unsuitable stock ones.

        The seed file calls this on install and the migration on update (a noupdate function does not
        run on update). A source the tenant already created under a starter name is adopted, not
        duplicated, so the unique name never fails the update. The first call is the one that archives;
        a later call leaves a stock source the tenant brought back alone, and a stock source the tenant
        renamed is never archived.
        """
        first = not self.env.ref('liwan_crm.source_whatsapp', raise_if_not_found=False)
        Source = self.with_context(active_test=False)
        xmlids = []
        for xmlid, name in STARTER_SOURCES.items():
            if self.env.ref(f'liwan_crm.{xmlid}', raise_if_not_found=False):
                continue
            source = Source.search([('name', '=', name)], limit=1) or self.create({'name': name})
            xmlids.append({'xml_id': f'liwan_crm.{xmlid}', 'record': source, 'noupdate': True})
        self.env['ir.model.data']._update_xmlids(xmlids)
        for xmlid, code in STARTER_CODES.items():
            source = self.env.ref(f'liwan_crm.{xmlid}')
            if not source.code:
                source.code = code
        if first:
            for xmlid, name in STOCK_SOURCES.items():
                stock = self.env.ref(f'utm.{xmlid}', raise_if_not_found=False)
                if stock and stock.name == name:
                    stock.active = False
