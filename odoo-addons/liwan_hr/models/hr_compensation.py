# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
from decimal import Decimal

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .payroll_math import eos_award, money

SAUDI_IBAN = re.compile(r'SA\d{22}')
# How the customer classifies its relationship with the person paid. The customer decides it, not
# LiwanOS: the label never changes a calculation and never blocks a run, approval or payment (owner
# decision 2026-10-27, B12). Only ``statutory_benefits_apply`` decides GOSI and end of service; the type
# only gives that switch its starting value.
EMPLOYEE_RELATIONSHIP = 'employee'
RELATIONSHIP_TYPES = [
    (EMPLOYEE_RELATIONSHIP, 'Employee'),
    ('independent_contractor', 'Independent contractor'),
    ('consultant', 'Consultant'),
    ('other_cooperation', 'Other cooperation arrangement'),
]


def normalize_iban(value):
    """The compact upper-case Saudi IBAN, or an empty string; ValueError when it is not one.

    Checked by shape (SA, 24 characters, digits) and the ISO 13616 mod-97 check. ``stdnum``
    cannot be used here: Odoo's import hook breaks its data file loading.
    """
    compact = re.sub(r'\s+', '', value or '').upper()
    if not compact:
        return ''
    rearranged = compact[4:] + compact[:4]
    digits = ''.join(str(int(char, 36)) for char in rearranged) if SAUDI_IBAN.fullmatch(compact) else ''
    if not digits or int(digits) % 97 != 1:
        msg = 'iban must be a valid Saudi IBAN'
        raise ValueError(msg)
    return compact


def statutory_benefits_default(relationship_type):
    """Whether GOSI and end of service apply by default to ``relationship_type``: only to an employee."""
    return relationship_type == EMPLOYEE_RELATIONSHIP


class LiwanHrCompensation(models.Model):
    """The payroll-only pay terms of one employee.

    Wages, IBAN and GOSI data live here and nowhere else: the employee record, the people
    picker and every general serializer never read this model, and only the payroll
    capabilities open it. Nationality and national ID stay on the stock employee version.
    """

    _name = 'liwan.hr.compensation'
    _inherit = ['liwan.hr.payroll.revisioned']
    _description = 'LiwanOS HR compensation'
    _liwan_scope = 'company'

    employee_id = fields.Many2one(
        'hr.employee', required=True, ondelete='restrict', index=True,
    )
    company_id = fields.Many2one(
        related='employee_id.company_id', store=True, index=True,
    )
    currency_id = fields.Many2one(related='company_id.currency_id')
    basic_wage = fields.Monetary(required=True)
    housing_allowance = fields.Monetary()
    transport_allowance = fields.Monetary()
    other_allowance = fields.Monetary()
    iban = fields.Char()
    bank_id = fields.Many2one('res.bank')
    gosi_number = fields.Char()
    gosi_registration_date = fields.Date()
    relationship_type = fields.Selection(RELATIONSHIP_TYPES, required=True, default=EMPLOYEE_RELATIONSHIP)
    # No field default: ``create`` and ``write`` take the starting value from the relationship type.
    statutory_benefits_apply = fields.Boolean(
        help='Whether GOSI contributions and the end-of-service award and provision are calculated. '
             'Wages and WPS are never affected.',
    )

    _employee_unique = models.Constraint(
        'UNIQUE(employee_id)', 'an employee has one compensation record',
    )
    _amounts_valid = models.Constraint(
        'CHECK(basic_wage > 0 AND housing_allowance >= 0 AND transport_allowance >= 0 AND other_allowance >= 0)',
        'basic wage must be positive and allowances must not be negative',
    )

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([
            {
                'statutory_benefits_apply': statutory_benefits_default(vals.get('relationship_type', EMPLOYEE_RELATIONSHIP)),
                **vals,
            }
            for vals in vals_list
        ])

    def write(self, vals):
        """A changed relationship type resets the switch to the type's default unless the same write sets it."""
        if 'relationship_type' not in vals or 'statutory_benefits_apply' in vals:
            return super().write(vals)
        changed = self.filtered(lambda record: record.relationship_type != vals['relationship_type'])
        reset = {**vals, 'statutory_benefits_apply': statutory_benefits_default(vals['relationship_type'])}
        super(LiwanHrCompensation, changed).write(reset)
        return super(LiwanHrCompensation, self - changed).write(vals)

    @api.constrains('iban')
    def _check_iban(self):
        for record in self:
            try:
                compact = normalize_iban(record.iban)
            except ValueError as error:
                raise ValidationError(self.env._('The IBAN must be a valid Saudi IBAN.')) from error
            if compact != (record.iban or ''):
                raise ValidationError(self.env._('The IBAN must be stored compact and upper-case.'))

    def _liwan_fixed_wage(self):
        """Basic wage plus every allowance: the wage of the end-of-service award and the day rate."""
        self.ensure_one()
        return (
            self._liwan_gosi_base()
            + Decimal(str(self.transport_allowance))
            + Decimal(str(self.other_allowance))
        )

    def _liwan_gosi_base(self):
        """Basic wage plus housing allowance: the base the GOSI contribution is taken on."""
        self.ensure_one()
        return Decimal(str(self.basic_wage)) + Decimal(str(self.housing_allowance))

    def _liwan_eos_award(self, years, case):
        """The end-of-service award of this person for ``years`` of service; zero when statutory benefits do not apply."""
        self.ensure_one()
        if not self.statutory_benefits_apply:
            return money(0)
        return eos_award(self._liwan_fixed_wage(), years, case)
