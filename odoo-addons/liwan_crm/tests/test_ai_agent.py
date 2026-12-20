# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from odoo.addons.liwan_api.tests.common import AiAgentCase, skip_without_ai_engine


@tagged('post_install', '-at_install', 'liwan')
class TestCrmAiAgent(AiAgentCase):
    agent_key = 'crm'

    def test_the_agent_and_its_tools_follow_the_capabilities(self):
        self.assert_agent_follows_capabilities()

    def test_the_crm_policies_are_declared_for_the_setup_agent_and_apply_through_the_settings_model(self):
        registry = self.env['liwan.ai.setting.registry']
        settings = registry._liwan_ai_setting_map()
        self.assertTrue({'crm.visibility', 'crm.followup_attempts', 'crm.after_attempts', 'crm.discount_allowed'} <= set(settings))
        skip_without_ai_engine(self, 'the CRM policies were declared and validated, their check and apply were not run')
        item = settings['crm.followup_attempts']
        with self.assertRaises(ValueError):
            registry._liwan_ai_check_value(item, 11)
        before, after = registry._liwan_ai_apply(item, registry._liwan_ai_check_value(item, 5))
        self.assertEqual((before, after), (2, 5))
        self.assertEqual(self.env['liwan.crm.settings']._liwan_effective()['followup_attempts'], 5)

    def test_each_selection_policy_names_every_option_in_both_languages(self):
        settings = self.env['liwan.ai.setting.registry']._liwan_ai_setting_map()
        selections = {key: item for key, item in settings.items() if key.startswith('crm.') and item['type'] == 'selection'}
        self.assertEqual(set(selections), {'crm.visibility', 'crm.after_attempts'})
        for key, item in selections.items():
            self.assertEqual(set(item['option_labels']), set(item['options']), key)
            self.assertTrue(all(label['ar'] and label['en'] for label in item['option_labels'].values()), key)
