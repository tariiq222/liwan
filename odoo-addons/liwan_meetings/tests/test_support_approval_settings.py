# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanMeetingsCase
from odoo.addons.liwan_api.tests.support_settings import SupportSettingsMixin


@tagged('post_install', '-at_install', 'liwan')
class TestMeetingsApprovalSettings(SupportSettingsMixin, LiwanMeetingsCase):
    """Who may schedule a meeting belongs to the customer: the policy gives every employee the right to."""

    settings_path = '/api/v1/meetings/settings'
    settings_model = 'liwan.meeting.settings'
    manage_capability = 'meetings.settings.manage'
    protected_settings = {'schedule_policy': 'all_employees'}
    open_settings = {'reminder_hours': 48, 'reference_prefix': 'MOM'}

    def settings_body(self, values, state):
        return {'values': values, 'revision': state['revision']}

    def test_support_saves_the_other_settings_before_anyone_saved_any(self):
        self.assertFalse(self.env[self.settings_model]._liwan_current())
        response = self.save_settings(self.settings_support, {'schedule_policy': 'organizers_only', 'reminder_hours': 12})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.stored_values(('schedule_policy', 'reminder_hours')), {
            'schedule_policy': 'organizers_only', 'reminder_hours': 12,
        })
