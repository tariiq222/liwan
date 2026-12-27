# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class LiwanHrPartner(models.Model):
    _inherit = 'res.partner'
    # Stock copies a contact's email onto the employee it is the work contact of, without a write of the employee.
    _liwan_approval_fields = frozenset({'email'})

    def _liwan_approval_matters(self, changes):
        """Stock copies the email with the phone, so another phone also moves an address that differs from the contact's."""
        return super()._liwan_approval_matters(changes) or (
            bool(changes.keys() & {'email', 'phone'})
            and self._liwan_moves_a_work_email(changes['email'][1] if 'email' in changes else self.email)
        )

    def _liwan_moves_a_work_email(self, email):
        """Whether an employee of this work contact, archived or not, would get another address with EMAIL.

        An employee who already holds EMAIL is the one whose own change, already asked about, reaches the contact here.
        The answer covers employees the caller cannot see: a contact is shared by the companies of the tenant.
        """
        return bool(self.env['hr.employee']._search(
            [('work_contact_id', 'in', self.ids), ('work_email', '!=', email)],
            active_test=False, bypass_access=True, limit=1,
        ))

    def _liwan_fence_merge(self, destination):
        """The merge gives the employees of these work contacts DESTINATION for theirs."""
        super()._liwan_fence_merge(destination)
        employees = self.env['hr.employee']
        employees.browse(
            employees._search([('work_contact_id', 'in', self.ids)], active_test=False, bypass_access=True),
        )._liwan_fence_support({'work_contact_id': destination.id})
