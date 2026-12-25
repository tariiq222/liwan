# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo import Command
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import LiwanApiCase, set_probe_feature
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


def set_hr_feature(case, key, enabled=True, retained=False):
    """Switch one HR feature for the length of a test, with what must switch with it.

    Opening a module opens HR and the modules it requires; closing HR or a module closes every module that needs it.
    The key leaves ``retained_read_features`` unless ``retained``, so switching an area off closes its reads too.
    """
    set_probe_feature(case, key, enabled=enabled, retained=retained)


def use_hr_decision_path(case):
    """Keep HR-native tests independent of the configured approval workflow."""
    if 'liwan.operation.process' in case.env.registry:
        processes = case.env['liwan.operation.process']
        if hasattr(processes, '_hr_leave_governing_process'):
            case.classPatch(type(processes), '_hr_leave_governing_process', lambda model, company: model.browse())
            case.classPatch(type(processes), '_hr_leave_is_being_edited', lambda model, company: False)


def live_support_user(env, login):
    """A vendor support account of the current company whose tenant keeps support access on; signs in with ``<login>_pass_123``."""
    env['liwan.entitlement.service']._liwan_profile().with_context(**{OPERATOR_CONTEXT: True}).write({'support_access_enabled': True})
    return new_test_user(
        env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_vendor_support',
        company_id=env.company.id, company_ids=[Command.set(env.company.ids)],
    )


def make_archivable(env, employees):
    """Give employees a departure date and a confirmed settlement, so the exit check lets them be archived.

    The settlement row is written directly: these tests are about the archive, not the settlement figures.
    """
    for employee in employees:
        departure = employee.departure_date or date.today()
        employee.write({'departure_date': departure})
        env['liwan.hr.payroll.eos.settlement'].create({
            'employee_id': employee.id, 'departure_date': departure, 'case': 'resignation', 'state': 'confirmed',
        })
    return employees


class LiwanHrCase(LiwanApiCase):
    """The shared liwan_api fixture (employee/admin users, api() helper) for the
    HR pillar's endpoint tests. HR records (departments, employees, documents)
    are created per test class, since each exercises a different shape."""

    use_native_leave_policy = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if cls.use_native_leave_policy:
            use_hr_decision_path(cls)
