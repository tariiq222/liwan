# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The five kinds of request a product sends to the Support Desk, and what a tenant decides about each.

The kinds are fixed by the integration contract. A tenant routes each to a team and words the next step the sender
shows. A row stores only what the tenant changed: a team, or the text of either language, and every empty value
answers the declared default, so a company with no row answers the defaults and no data migration exists.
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
# The two languages of a next step, in the order of the defaults below.
ARABIC = 'ar'
ENGLISH = 'en'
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
    # The tickets of this kind go to the team: under the team visibility it decides who reads them.
    _liwan_approval_fields = frozenset({'team_id'})

    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True, ondelete='cascade',
    )
    code = fields.Selection(REQUEST_TYPES, required=True)
    team_id = fields.Many2one('helpdesk.ticket.team', ondelete='restrict')
    # Empty means the declared default of the code.
    next_step_ar = fields.Text()
    next_step_en = fields.Text()

    _company_code_unique = models.Constraint(
        'UNIQUE(company_id, code)', 'one Support Desk request type row per company and code',
    )
    _next_step_ar_length = models.Constraint(
        f'CHECK(next_step_ar IS NULL OR char_length(next_step_ar) BETWEEN 1 AND {NEXT_STEP_MAX})',
        f'the Arabic next step is 1 to {NEXT_STEP_MAX} characters',
    )
    _next_step_en_length = models.Constraint(
        f'CHECK(next_step_en IS NULL OR char_length(next_step_en) BETWEEN 1 AND {NEXT_STEP_MAX})',
        f'the English next step is 1 to {NEXT_STEP_MAX} characters',
    )

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """Only a request type that already has a team is fenced: naming its first one stays part of the setup."""
        held = self.browse() if vals is None and not deleted else self.filtered('team_id')
        super(LiwanHelpdeskRequestType, held)._liwan_fence_approvals(vals, deleted=deleted)

    @api.model
    def _liwan_for(self, company, code):
        """The row of ``company`` for ``code``, or an empty one (no team, every text the default) when it changed nothing."""
        row = self.search([('company_id', '=', company.id), ('code', '=', code)], limit=1)
        return row or self.new({'company_id': company.id, 'code': code})

    @api.model
    def _liwan_save(self, company, code, values):
        """Change ``values`` of the row of ``company`` for ``code``, creating the row on the first change.

        The new row holds only ``values``: whatever the tenant did not change keeps following the defaults.
        """
        row = self._liwan_for(company, code)
        if row.id:
            row.write(values)
        elif any(values.values()):
            row = self.create({'company_id': company.id, 'code': code, **values})
        return row

    def _liwan_next_step(self, language):
        """The next step text in ``language`` (``ENGLISH`` or ``ARABIC``): the tenant's, else the default of the code."""
        self.ensure_one()
        default_ar, default_en = DEFAULT_NEXT_STEPS[self.code]
        return (self.next_step_en or default_en) if language == ENGLISH else (self.next_step_ar or default_ar)
