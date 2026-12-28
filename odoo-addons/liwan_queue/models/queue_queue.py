# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .queue_settings import POINT_WORD_CHOICES, POINT_WORDS, _range_check

CALL_ORDERS = (
    ('promised_time', 'Promised time'),
    ('arrival', 'Arrival'),
    ('booked_first', 'Booked first'),
    ('ratio', 'Ratio'),
    ('separate', 'Separate lists'),
)


class LiwanQueueQueue(models.Model):
    """A service of one branch: what a ticket is taken for."""

    _name = 'liwan.queue.queue'
    _description = 'LiwanOS queue service'
    _liwan_scope = 'company'
    _rec_name = 'name_ar'
    _order = 'sequence, id'

    company_id = fields.Many2one(
        'res.company', required=True, index=True, ondelete='cascade', default=lambda self: self.env.company,
    )
    name_ar = fields.Char(required=True)
    name_en = fields.Char(required=True)
    public_label = fields.Char(required=True)
    prefix = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    point_word = fields.Selection((('inherit', 'Branch default'),) + POINT_WORD_CHOICES, required=True, default='inherit')
    point_word_custom_ar = fields.Char()
    point_word_custom_en = fields.Char()
    call_order = fields.Selection(CALL_ORDERS, required=True, default='promised_time')
    booked_ratio = fields.Integer(required=True, default=2)
    window_before_minutes = fields.Integer(required=True, default=15)
    window_after_minutes = fields.Integer(required=True, default=15)
    no_show_action = fields.Selection(
        [('close', 'Close'), ('back_of_line', 'Back of the line')], required=True, default='close',
    )
    long_wait_minutes = fields.Integer(required=True, default=0)

    _prefix_unique = models.Constraint('UNIQUE(company_id, prefix)', 'a prefix belongs to one service of a branch')
    _prefix_format = models.Constraint("CHECK(prefix ~ '^[A-Z]{1,3}$')", 'the prefix is 1 to 3 of A-Z')
    _booked_ratio_range = _range_check('booked_ratio')
    _window_before_range = _range_check('window_before_minutes')
    _window_after_range = _range_check('window_after_minutes')
    _long_wait_range = _range_check('long_wait_minutes')

    @api.constrains('point_word', 'point_word_custom_ar', 'point_word_custom_en')
    def _check_custom_point_word(self):
        for queue in self:
            if queue.point_word == 'custom' and not (queue.point_word_custom_ar and queue.point_word_custom_en):
                raise ValidationError(self.env._('A custom point word needs both Arabic and English.'))

    def _liwan_point_word(self):
        """``(ar, en)`` of what a point of this service is called: its own word, else the branch default."""
        self.ensure_one()
        word, custom = self.point_word, (self.point_word_custom_ar, self.point_word_custom_en)
        if word == 'inherit':
            Settings = self.env['liwan.queue.settings']
            word = Settings._liwan_value(self.company_id, 'default_point_word')
            custom = tuple(
                Settings._liwan_value(self.company_id, name)
                for name in ('point_word_custom_ar', 'point_word_custom_en')
            )
        return custom if word == 'custom' else POINT_WORDS[word]
