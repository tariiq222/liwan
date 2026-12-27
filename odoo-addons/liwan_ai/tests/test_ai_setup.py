# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_ai.tests.common import AiProbe, configure_usage_root
from odoo.addons.liwan_api.models.ai_tool_registry import ISOLATE_END, ISOLATE_START
from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


def isolated(text):
    return f'{ISOLATE_START}{text}{ISOLATE_END}'


MESSAGE = {
    'conversation_id': 'r_setup_01', 'kind': 'setup', 'tool_name': None, 'input': None,
    'result': 'ok', 'http_status': None, 'draft': None, 'approved': None, 'expected_billing': 'setup',
}


@tagged('post_install', '-at_install', 'liwan')
class TestAiSettingRegistry(AiProbe, LiwanApiCase):

    def _rejected(self, settings, fragment):
        self.patch(type(self.env['liwan.ai.setting.registry']), '_liwan_ai_setting_definitions', lambda model: settings)
        with self.assertRaises(ValidationError) as caught:
            self.env['liwan.ai.setting.registry']._liwan_ai_setting_map()
        self.assertIn(fragment, str(caught.exception))

    def test_a_declaration_must_match_its_settings_field(self):
        base = dict(self.env['liwan.ai.setting.registry']._liwan_ai_setting_map()['ai.external_send'])
        self._rejected(({**base, 'options': ['draft_only', 'shout']},), 'options')
        self._rejected(({**base, 'type': 'integer', 'min': 0, 'max': 1},), 'is not a integer field')
        self._rejected(({**base, 'field': 'nope'},), 'is not a selection field')
        self._rejected(({**base, 'key': 'crm.external_send'},), 'prefix must match owner')
        self._rejected(({**base, 'scope': 'user'},), 'scope')
        self._rejected((base, base), 'duplicate')

    def test_a_selection_declares_an_ar_and_en_label_for_every_option(self):
        settings = self.env['liwan.ai.setting.registry']._liwan_ai_setting_map()
        base, integer = dict(settings['ai.external_send']), dict(settings['ai.messages_per_user_monthly'])
        labels = base['option_labels']
        for broken in (
            None, {}, {'draft_only': labels['draft_only']}, {**labels, 'shout': labels['approve']},
            {**labels, 'approve': {'ar': 'x'}}, {**labels, 'approve': {'ar': 'x', 'en': ''}},
            {**labels, 'approve': {'ar': 'x', 'en': 'y', 'fr': 'z'}}, {**labels, 'approve': 'send'},
        ):
            self._rejected(({**base, 'option_labels': broken},), 'option_labels')
        without = {key: value for key, value in base.items() if key != 'option_labels'}
        self._rejected((without,), 'option_labels')
        self._rejected(({**integer, 'option_labels': labels},), 'only a selection setting')

    def test_an_integer_setting_declares_its_unit_and_what_zero_means(self):
        settings = self.env['liwan.ai.setting.registry']._liwan_ai_setting_map()
        ceiling, per_user = dict(settings['ai.monthly_spend_ceiling']), dict(settings['ai.messages_per_user_monthly'])
        label = {'ar': 'x', 'en': 'y'}
        for broken in (
            {'scale': 100_000}, {'unit': label}, {'scale': 100_000, 'unit': label, 'zero': None, 'extra': 1},
            {'scale': 15, 'unit': label, 'zero': label}, {'scale': 1, 'unit': label, 'zero': label},
            {'scale': 20, 'unit': label, 'zero': label}, {'scale': 200_000, 'unit': label, 'zero': label}, {'scale': 500, 'unit': label, 'zero': label},
            {'scale': 100_000, 'unit': {'ar': 'x'}, 'zero': label}, {'zero': {'ar': 'x', 'en': ''}}, {'zero': 'none'}, {}, 'plain',
        ):
            self._rejected(({**ceiling, 'display': broken},), 'display' if broken else 'zero')
        without = {key: value for key, value in per_user.items() if key != 'display'}
        self._rejected((without,), 'what zero means')
        self.patch(type(self.env['liwan.ai.setting.registry']), '_liwan_ai_setting_definitions', lambda model: ({**per_user, 'display': {'zero': 'plain'}},))
        self.assertEqual(self.env['liwan.ai.setting.registry']._liwan_ai_setting_map()['ai.messages_per_user_monthly']['display'], {'zero': 'plain'})
        selection = dict(settings['ai.external_send'])
        self._rejected(({**selection, 'display': {'zero': 'plain'}},), 'only an integer setting')

    def test_every_installed_integer_setting_that_may_be_zero_states_what_zero_means(self):
        for key, item in self.env['liwan.ai.setting.registry']._liwan_ai_setting_map().items():
            if item['type'] == 'integer' and item['min'] == 0:
                self.assertIn('zero', item.get('display', {}), key)

    def test_every_installed_selection_setting_labels_all_its_options(self):
        for key, item in self.env['liwan.ai.setting.registry']._liwan_ai_setting_map().items():
            if item['type'] == 'selection':
                self.assertEqual(set(item['option_labels']), set(item['options']), key)


@tagged('post_install', '-at_install', 'liwan')
class TestAiSetupAgent(AiProbe, LiwanApiCase):

    def setUp(self):
        super().setUp()
        configure_usage_root(self)
        self._grant_ai_use(self.employee)
        self.manager = new_test_user(
            self.env, login='ai_setup_admin', password='ai_setup_admin_pass_123', name='Sara',
            groups='liwan_core.group_employee,liwan_ai.group_cap_ai_use',
        )
        self._grant_ai_settings_only(self.manager)

    def _grant_ai_settings_only(self, user):
        """The real capability lookup, with ``ai.settings.manage`` granted to ``user`` alone."""
        user.write({'group_ids': [Command.link(self.env.ref('liwan_ai.group_cap_ai_settings_manage').id)]})
        access = type(self.env['liwan.access.service'])
        original = access._liwan_has_capability

        def has_capability(model, who, key, record=None, company=None):
            if key == 'ai.settings.manage':
                return who == user
            return original(model, who, key, record=record, company=company)

        self.patch(access, '_liwan_has_capability', has_capability)

    def _as(self, login):
        self.authenticate(login, f'{login}_pass_123')

    def test_only_the_settings_a_user_may_change_are_listed_and_applied(self):
        self._as('api_emp')
        self.assertNotIn('ai.external_send', [item['key'] for item in self.api('GET', '/api/v1/ai/setup/settings').json()['items']])
        self.assertEqual(self.api('POST', '/api/v1/ai/setup/settings/ai.external_send', {'value': 'approve', 'expected': 'draft_only'}).status_code, 404)
        self._as('ai_setup_admin')
        listed = {item['key']: item for item in self.api('GET', '/api/v1/ai/setup/settings').json()['items']}
        self.assertEqual(listed['ai.external_send']['value'], 'draft_only')
        self.assertEqual(listed['ai.external_send']['options'], ['draft_only', 'approve'])
        self.assertEqual(listed['ai.messages_per_user_monthly']['max'], 100000)
        bad = self.api('POST', '/api/v1/ai/setup/settings/ai.external_send', {'value': 'shout', 'expected': 'draft_only'})
        self.assertEqual((bad.status_code, bad.json()['field']), (422, 'value'))
        self.assertEqual(self.api('POST', '/api/v1/ai/setup/settings/ai.messages_per_user_monthly', {'value': -1, 'expected': 0}).status_code, 422)
        self.assertEqual(self.api('POST', '/api/v1/ai/setup/settings/ai.external_send', {'value': 'approve'}).status_code, 422)
        stale = self.api('POST', '/api/v1/ai/setup/settings/ai.external_send', {'value': 'approve', 'expected': 'approve'})
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'conflict'))
        applied = self.api('POST', '/api/v1/ai/setup/settings/ai.external_send', {'value': 'approve', 'expected': 'draft_only'}).json()
        self.assertEqual(applied, {'key': 'ai.external_send', 'before': 'draft_only', 'after': 'approve'})
        settings = self.env['liwan.ai.settings']._liwan_current()
        self.assertEqual((settings.external_send, settings.revision), ('approve', 2))
        entry = self.env['liwan.access.audit'].search([('action', '=', 'ai.setting.apply')], limit=1)
        self.assertEqual((entry.before['value'], entry.after['value'], entry.actor_id), ('draft_only', 'approve', self.manager))

    def _card(self, key, value, expected=None):
        response = self.api('POST', '/api/v1/ai/tools/preview', {
            'tool': 'ai.apply_setting', 'mode': 'setup', 'input': {'key': key, 'value': value, 'expected': expected if expected is not None else value},
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['summary']

    def test_the_card_names_the_setting_its_real_value_now_and_the_new_one(self):
        self._as('ai_setup_admin')
        # The current value is read as the caller; the model's ``expected`` never reaches the sentence.
        self.assertEqual(self._card('ai.external_send', 'approve', expected='approve'), {
            'ar': 'سأغيّر إعداد «التواصل مع جهات خارجية» من «مسودة فقط» إلى «إرسال بعد موافقة الموظف»',
            'en': 'I will change the setting "Contact with outside parties" from "Draft only" to "Send after the employee approves"',
        })
        self.env['liwan.ai.settings']._liwan_current().external_send = 'approve'
        self.assertEqual(self._card('ai.external_send', 'draft_only')['en'],
                         'I will change the setting "Contact with outside parties" from "Send after the employee approves" to "Draft only"')
        self.assertEqual(self._card('ai.messages_per_user_monthly', 50), {
            'ar': 'سأغيّر إعداد «رسائل كل موظف شهريًا» من «حد الباقة فقط» إلى «50»',
            'en': 'I will change the setting "Messages per employee each month" from "the plan limit only" to "50"',
        })
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({'features': {**(profile.features or {}), 'ai.knowledge': True}})
        self.assertEqual(self._card('ai.knowledge_enabled', True), {
            'ar': 'سأغيّر إعداد «البحث في سجلات الشركة» من «متوقف» إلى «مفعّل»',
            'en': 'I will change the setting "Search the company\'s records" from "off" to "on"',
        })
        self.env['liwan.ai.settings']._liwan_current().knowledge_enabled = True
        self.assertEqual(self._card('ai.knowledge_enabled', False)['ar'], 'سأغيّر إعداد «البحث في سجلات الشركة» من «مفعّل» إلى «متوقف»')

    def test_an_integer_setting_states_its_unit_and_what_zero_means_without_rounding(self):
        self._as('ai_setup_admin')
        key = 'ai.monthly_spend_ceiling'
        self.assertEqual(self._card(key, 500000), {
            'ar': 'سأغيّر إعداد «سقف الإنفاق الشهري على المساعد» من «بلا سقف» إلى «5.00 دولار»',
            'en': 'I will change the setting "Monthly spending ceiling for the assistant" from "no ceiling" to "5.00 USD"',
        })
        self.assertTrue(self._card(key, 12345)['en'].endswith('to "0.12345 USD"'))
        self.assertTrue(self._card(key, 150)['ar'].endswith('إلى «0.0015 دولار»'))
        self.assertTrue(self._card(key, 2147483647)['en'].endswith('to "21474.83647 USD"'))
        self.assertTrue(self._card(key, 0)['ar'].endswith('إلى «بلا سقف»'))
        self.env['liwan.ai.settings']._liwan_current().monthly_spend_ceiling = 12345
        self.assertIn('من «0.12345 دولار» إلى «بلا سقف»', self._card(key, 0)['ar'])
        self.assertIn('from "0.12345 USD" to "no ceiling"', self._card(key, 0)['en'])
        self.assertTrue(self._card('ai.messages_per_user_monthly', 0)['en'].endswith('to "the plan limit only"'))

    def test_a_setting_the_caller_may_not_manage_or_that_does_not_exist_is_named_by_its_key(self):
        card = {
            'ar': 'سأغيّر الإعداد «{key}» إلى «{value}» (لا يظهر لك هذا الإعداد وقد يُرفض التنفيذ)',
            'en': 'I will change the setting "{key}" to "{value}" (this setting is not visible to you and the change may be refused)',
        }
        self._as('api_emp')
        for key, value, shown_ar, shown_en in (
            ('ai.external_send', 'approve', isolated('approve'), isolated('approve')),
            ('ai.no_such_setting', 3, isolated('3'), isolated('3')),
            ('ai.knowledge_enabled', True, 'مفعّل', 'on'),
        ):
            self.assertEqual(self._card(key, value), {
                'ar': card['ar'].format(key=key, value=shown_ar), 'en': card['en'].format(key=key, value=shown_en),
            })

    def test_a_value_of_an_unknown_setting_cannot_alter_the_sentence(self):
        self._as('api_emp')
        for value, shown in (
            ('x» إلى «y', 'x› إلى ‹y'), ('x" to "y', 'x″ to ″y'), ('\u202eab\u2067', 'ab'), ('a\u200bb', 'ab'),
        ):
            card = self._card('ai.no_such_setting', value)
            self.assertIn(f'إلى «{isolated(shown)}» (', card['ar'], repr(value))
            self.assertIn(f'to "{isolated(shown)}" (', card['en'], repr(value))
            for hidden in ('\u202e', '\u2067', '\u200b'):
                self.assertNotIn(hidden, card['ar'] + card['en'])
        for value in ('\u200b', '\u202e\u2066', '  '):
            card = self._card('ai.no_such_setting', value)
            self.assertIn('إلى «قيمة فارغة» (', card['ar'])
            self.assertIn('to "an empty value" (', card['en'])

    def test_a_pattern_matches_the_whole_value_so_a_trailing_newline_is_refused(self):
        self._as('ai_setup_admin')
        body = {'tool': 'ai.apply_setting', 'mode': 'setup', 'input': {'key': 'ai.external_send\n', 'value': 'approve', 'expected': 'approve'}}
        response = self.api('POST', '/api/v1/ai/tools/preview', body)
        self.assertEqual((response.status_code, response.json()['field']), (422, 'input.key'))

    def test_a_value_of_the_wrong_type_never_crashes_the_card(self):
        self._as('ai_setup_admin')
        for key, value, shown in (
            ('ai.messages_per_user_monthly', 'many', isolated('many')),
            ('ai.messages_per_user_monthly', True, 'مفعّل'),
            ('ai.external_send', 'shout', isolated('shout')),
            ('ai.external_send', 3, isolated('3')),
            ('ai.knowledge_enabled', 'yes', isolated('yes')),
        ):
            self.assertTrue(self._card(key, value)['ar'].endswith(f'إلى «{shown}»'), (key, value))
        long = self._card('ai.messages_per_user_monthly', 'x' * 300)['ar']
        self.assertIn('«' + isolated('x' * 79 + '…') + '»', long)
        self.assertIn('إلى «قيمة فارغة»', self._card('ai.messages_per_user_monthly', '\u200b')['ar'])
        listed = self.api('POST', '/api/v1/ai/tools/preview', {
            'tool': 'ai.apply_setting', 'mode': 'setup', 'input': {'key': 'ai.external_send', 'value': ['approve'], 'expected': 'draft_only'},
        })
        self.assertEqual((listed.status_code, listed.json()['field']), (422, 'input.value'))

    def test_the_setup_tools_live_only_in_a_setup_conversation(self):
        self._as('api_emp')
        ordinary = self.api('GET', '/api/v1/ai/tools').json()
        self.assertFalse([item for item in ordinary['items'] if item['name'].startswith('ai.')])
        setup = self.url_open('/api/v1/ai/tools?mode=setup').json()
        self.assertEqual({item['name'] for item in setup['items']}, {'ai.readiness', 'ai.list_settings', 'ai.apply_setting'})
        self.assertEqual([agent['key'] for agent in setup['agents']], ['ai'])
        self.assertEqual(self.url_open('/api/v1/ai/tools?mode=shout').status_code, 422)

    def test_setup_messages_spend_the_assistance_budget_never_the_package(self):
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**(profile.features or {}), 'ai.assist.monthly': 1, 'ai.messages.monthly': 0},
        })
        self._grant_ai_use(self.manager)
        with self.assertRaises(AccessError):  # the setup assistant serves those who may change a setting
            self.env['liwan.ai.audit'].with_user(self.employee).create(MESSAGE)
        Audit = self.env['liwan.ai.audit'].with_user(self.manager)
        Audit.create(MESSAGE)  # a package with no message left still runs the setup agent
        with self.assertRaises(LiwanAccessRule) as caught:
            Audit.create(MESSAGE)
        self.assertEqual(caught.exception.details['limit_key'], 'ai.assist.monthly')
        self.assertEqual(Audit._liwan_ai_count_messages(), 0)
        self.assertEqual(Audit._liwan_ai_count_messages(kinds=('setup',)), 1)

    def test_a_conversation_keeps_the_mode_it_started_in(self):
        self._grant_ai_use(self.manager)
        Audit = self.env['liwan.ai.audit'].with_user(self.manager)
        Audit.create(MESSAGE)
        with self.assertRaises(ValidationError) as caught:
            Audit.create({**MESSAGE, 'kind': 'message', 'expected_billing': 'platform'})
        self.assertEqual(caught.exception.liwan_code, 'mode_mismatch')
        self.assertEqual(Audit._liwan_ai_conversation_mode('r_setup_01'), 'setup')
        self.assertIsNone(Audit._liwan_ai_conversation_mode('r_unknown'))
        self._as('ai_setup_admin')
        self.assertEqual(self.api('GET', '/api/v1/ai/conversations/r_setup_01/mode').json(), {'mode': 'setup'})

    def test_a_conversation_keeps_its_mode_across_the_companies_of_its_user(self):
        self._grant_ai_use(self.manager)
        self.env['liwan.ai.audit'].with_user(self.manager).create(MESSAGE)
        self._start_run(self.manager, 'r_paid_01')
        other = self.env['res.company'].create({'name': 'AI second company'})
        self.manager.write({'company_ids': [Command.link(other.id)]})
        self.env['liwan.access.assignment'].create({
            'user_id': self.manager.id, 'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': other.id,
        })
        # The AI service holds one conversation for the user, whichever company a message comes from.
        other_audit = self.env['liwan.ai.audit'].with_user(self.manager).with_context(allowed_company_ids=[other.id])
        self.assertEqual(other_audit._liwan_ai_conversation_mode(MESSAGE['conversation_id']), 'setup')
        self.assertEqual(other_audit._liwan_ai_conversation_mode('r_paid_01'), 'assistant')
        for conversation_id, kind, billing in (
            ('r_paid_01', 'help', 'setup'),
            (MESSAGE['conversation_id'], 'message', 'platform'),
            (MESSAGE['conversation_id'], 'help', 'setup'),
        ):
            with self.subTest(conversation=conversation_id, kind=kind), self.assertRaises(ValidationError) as caught:
                other_audit.create({**MESSAGE, 'conversation_id': conversation_id, 'kind': kind, 'expected_billing': billing})
            self.assertEqual(caught.exception.liwan_code, 'mode_mismatch')
        # The same mode goes on from the other company.
        self.assertTrue(other_audit.create({
            **MESSAGE, 'conversation_id': 'r_paid_01', 'kind': 'message', 'expected_billing': 'platform',
        }))

    def test_conversation_mode_is_scoped_to_its_user(self):
        self._grant_ai_use(self.manager)
        self.env['liwan.ai.audit'].with_user(self.manager).create(MESSAGE)
        other_audit = self.env['liwan.ai.audit'].with_user(self.employee)
        self.assertIsNone(other_audit._liwan_ai_conversation_mode(MESSAGE['conversation_id']))
        other_audit._liwan_ai_check_mode([{'kind': 'help', 'conversation_id': MESSAGE['conversation_id']}])

    def _no_record_checks(self):
        self.patch(type(self.env['liwan.ai.readiness']), '_liwan_ai_record_checks', lambda model: ())

    def test_the_readiness_check_lists_only_what_the_caller_may_see_and_changes_nothing(self):
        self._no_record_checks()
        self._as('api_emp')
        self.assertEqual(self.api('GET', '/api/v1/ai/setup/readiness').json(), {'items': [], 'total': 0})
        self.patch(type(self.env['liwan.ai.settings']), '_liwan_current', lambda model: model.browse())
        self.assertEqual(self.api('GET', '/api/v1/ai/setup/readiness').json(), {'items': [], 'total': 0})
        self._as('ai_setup_admin')
        items = self.api('GET', '/api/v1/ai/setup/readiness').json()['items']
        self.assertEqual([item['key'] for item in items], ['settings.ai'])
        # An unsigned acknowledgement is never listed: no run, and so no readiness check, happens without one.
        self.assertNotIn('ai.consent', [item['key'] for item in items])

    def test_unsaved_settings_are_grouped_by_application_and_point_to_the_settings_home(self):
        self._no_record_checks()
        self.patch(type(self.env['liwan.ai.settings']), '_liwan_current', lambda model: model.browse())
        self._as('ai_setup_admin')
        unsaved = {item['key']: item for item in self.api('GET', '/api/v1/ai/setup/readiness').json()['items']}['settings.ai']
        self.assertEqual((unsaved['page'], unsaved['severity']), ('/settings', 'recommended'))
        self.assertIn('رسائل كل موظف شهريًا', unsaved['label']['ar'])
        self.assertIn('Messages per employee each month', unsaved['label']['en'])

    def test_users_without_a_role_are_counted_only_for_a_reader_of_users(self):
        self._no_record_checks()
        new_test_user(self.env, login='ai_roleless', password='ai_roleless_pass_123', name='Roleless', groups='base.group_user')
        reader_role = self.env['liwan.access.role'].create({
            'name_ar': 'قارئ المستخدمين', 'company_id': self.env.company.id,
            'permission_ids': [(6, 0, self.env['liwan.access.permission'].search([('key', 'in', ('access.users.read', 'access.roles.read', 'ai.use'))]).ids)],
        })
        reader = new_test_user(self.env, login='ai_users_reader', password='ai_users_reader_pass_123', name='Reader', groups='base.group_user,liwan_ai.group_cap_ai_use')
        self.env['liwan.access.assignment'].create({'user_id': reader.id, 'role_id': reader_role.id, 'company_id': self.env.company.id})
        entry = self.env['liwan.ai.readiness'].with_user(reader)._liwan_ai_user_items()
        self.assertEqual([item['key'] for item in entry], ['access.users_without_role'])
        self.assertEqual(entry[0]['page'], '/settings/team/users')
        self.assertEqual(self.env['liwan.ai.readiness'].with_user(self.employee)._liwan_ai_user_items(), [])
        self._as('ai_users_reader')
        self.assertEqual([item['key'] for item in self.api('GET', '/api/v1/ai/setup/readiness').json()['items']], ['access.users_without_role'])

    def test_an_application_declares_what_it_expects_to_hold_once_in_use(self):
        check = {
            'key': 'ai.consents', 'owner': 'liwan_ai', 'feature_key': 'ai.enabled', 'model': 'liwan.ai.consent',
            'capability': 'ai.use', 'label_ar': 'لا إقرارات بعد', 'label_en': 'No acknowledgements yet', 'page': '/settings/apps/ai',
        }
        registry = type(self.env['liwan.ai.readiness'])
        self.patch(registry, '_liwan_ai_record_checks', lambda model: (check,))
        # The reader needs the ACL group of liwan.ai.consent, not only the capability: without it the count raises an
        # AccessError and the check is skipped. With liwan_api and liwan_ai alone the admin does not hold that group.
        # base.user_admin is vendor support and holds no AI key, so the reader is a real customer admin with the employee role.
        admin = new_test_user(self.env, login='ai_record_admin', groups='base.group_user')
        for role_xmlid in ('liwan_core.role_system_admin', 'liwan_core.role_employee'):
            self.env['liwan.access.assignment'].create({
                'user_id': admin.id, 'role_id': self.env.ref(role_xmlid).id, 'company_id': self.env.company.id,
            })
        self._grant_ai_use(admin)
        readiness = self.env['liwan.ai.readiness'].with_user(admin)
        self.assertEqual([entry['key'] for entry in readiness._liwan_ai_record_items()], ['records.ai.consents'])
        self.assertEqual(readiness._liwan_ai_record_items()[0]['severity'], 'optional')
        # A domain narrows which records count: none matches, so the application still looks unused.
        self.patch(registry, '_liwan_ai_record_checks', lambda model: ({**check, 'domain': [('id', '=', 0)]},))
        self.assertEqual(len(readiness._liwan_ai_record_items()), 1)
        for broken, fragment in (({**check, 'page': 'settings'}, 'page'), ({**check, 'key': 'crm.consents'}, 'prefix'), ({**check, 'model': 'no.such'}, 'page'), ({**check, 'domain': 'x'}, 'domain')):
            self.patch(registry, '_liwan_ai_record_checks', lambda model, broken=broken: (broken,))
            with self.assertRaises(ValidationError) as caught:
                self.env['liwan.ai.readiness']._liwan_ai_check_map()
            self.assertIn(fragment, str(caught.exception))
