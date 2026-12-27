# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.liwan_ai.tests.common import PROBE_TOOLS, AiProbe
from odoo.addons.liwan_api.tests.common import LiwanApiCase

CLINICAL_FIELDS = (
    'complaint', 'complaints', 'symptoms', 'vitals', 'prescription', 'prescriptions', 'treatment_plan', 'treatment_plans',
    'lab_result', 'lab_results', 'risk_level', 'safety_plan', 'therapy_notes', 'report_body', 'medical_report',
    'medical_reports', 'identity_number', 'l10n_sa_edi_additional_identification_number',
)


@tagged('post_install', '-at_install', 'liwan')
class TestAiSensitiveClinicalFields(AiProbe, LiwanApiCase):

    def setUp(self):
        super().setUp()
        self._install_probe()

    def test_a_tool_returning_a_clinical_or_identity_field_is_refused(self):
        registry = self.env['liwan.ai.tool.registry']
        for field in CLINICAL_FIELDS:
            tool = {**PROBE_TOOLS[0], 'result_summary': [f'items[].{field}']}
            self.patch(type(registry), '_liwan_ai_tool_definitions', lambda model, tool=tool: (tool,))
            with self.subTest(field=field), self.assertRaises(ValidationError) as caught:
                registry._liwan_ai_tool_map()
            self.assertIn(f'sensitive field {field}', str(caught.exception))

    def test_the_catalog_blocks_the_clinical_and_identity_fields(self):
        self._grant_ai_use(self.employee)
        self.authenticate('api_emp', 'api_emp_pass_123')
        blocked = self.api('GET', '/api/v1/ai/tools').json()['blocked_fields']
        self.assertEqual(set(CLINICAL_FIELDS) - set(blocked), set())
