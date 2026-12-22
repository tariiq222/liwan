# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The five kinds of request a product sends to the Support Desk, and what a tenant decides about each.

The kinds are fixed by the integration contract. A tenant routes each to a team and words the next step the sender
shows; nothing is stored until it changes one, so a company with no row answers the declared defaults and no data
migration exists.
"""
from odoo import api, fields, models

REQUEST_TYPES = (
    ('feedback', 'Feedback'),
    ('issue', 'Issue'),
    ('app_trial', 'Application trial'),
    ('subscription_change', 'Subscription change'),
    ('subscription_cancel', 'Subscription cancellation'),
)
REQUEST_TYPE_CODES = tuple(code for code, _label in REQUEST_TYPES)
# What the sender is told happens next when the tenant words nothing itself: Arabic first, then English.
DEFAULT_NEXT_STEPS = {
    'feedback': (
        'شكرًا لملاحظاتك. وصلت إلى فريق الدعم وسنراجعها.',
        'Thank you for your feedback. It reached our support team and we will review it.',
    ),
    'issue': (
        'استلمنا بلاغك وسيتواصل معك فريق الدعم قريبًا.',
        'We received your report and our support team will contact you soon.',
    ),
    'app_trial': (
        'استلمنا طلب تجربة التطبيق وسنتواصل معك لتفعيلها.',
        'We received your application trial request and will contact you to activate it.',
    ),
    'subscription_change': (
        'استلمنا طلب تغيير الاشتراك وسنراجعه ونتواصل معك.',
        'We received your subscription change request and will review it and contact you.',
    ),
    'subscription_cancel': (
        'استلمنا طلب إلغاء الاشتراك وسنتواصل معك لتأكيده.',
        'We received your subscription cancellation request and will contact you to confirm it.',
    ),
}
NEXT_STEP_MAX = 500


class LiwanHelpdeskRequestType(models.Model):
    _name = 'liwan.helpdesk.request.type'
    _description = 'Support Desk request type'
    _liwan_scope = 'company'
    _order = 'id'

    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True, ondelete='cascade',
    )
    code = fields.Selection(REQUEST_TYPES, required=True)
    team_id = fields.Many2one('helpdesk.ticket.team', ondelete='restrict')
    next_step_ar = fields.Text(required=True)
    next_step_en = fields.Text(required=True)

    _company_code_unique = models.Constraint(
        'UNIQUE(company_id, code)', 'one Support Desk request type row per company and code',
    )
    _next_step_ar_length = models.Constraint(
        f'CHECK(char_length(next_step_ar) BETWEEN 1 AND {NEXT_STEP_MAX})',
        f'the Arabic next step is 1 to {NEXT_STEP_MAX} characters',
    )
    _next_step_en_length = models.Constraint(
        f'CHECK(char_length(next_step_en) BETWEEN 1 AND {NEXT_STEP_MAX})',
        f'the English next step is 1 to {NEXT_STEP_MAX} characters',
    )

    @api.model
    def _liwan_defaults(self, company, code):
        next_step_ar, next_step_en = DEFAULT_NEXT_STEPS[code]
        return {'company_id': company.id, 'code': code, 'next_step_ar': next_step_ar, 'next_step_en': next_step_en}

    @api.model
    def _liwan_for(self, company, code):
        """The row of ``company`` for ``code``, or the declared defaults (no team) when the tenant changed nothing."""
        row = self.search([('company_id', '=', company.id), ('code', '=', code)], limit=1)
        return row or self.new(self._liwan_defaults(company, code))

    @api.model
    def _liwan_save(self, company, code, values):
        """Change ``values`` of the row of ``company`` for ``code``, creating it from the defaults on the first change."""
        row = self._liwan_for(company, code)
        if row.id:
            row.write(values)
        elif values:
            row = self.create({**self._liwan_defaults(company, code), **values})
        return row
