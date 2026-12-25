# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from odoo.addons.liwan_ai.controllers.preview_parsing import check_input
from odoo.addons.liwan_ai.tests.common import CREATE_CAP, READ_CAP, WRITE_CAP, AiProbe
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.models.ai_tool_registry import (
    ISOLATE_END,
    ISOLATE_START,
    clip_text,
)
from odoo.addons.liwan_api.tests.common import LiwanApiCase, set_probe_feature
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

PATH = '/api/v1/ai/tools/preview'
RENAME = {'tool': 'probe.rename_thing', 'input': {'thing_id': 7, 'name': 'Spare'}}
DRAFT = {'tool': 'probe.draft_thing', 'input': {'name': 'Spare'}}


@tagged('post_install', '-at_install', 'liwan')
class TestAiToolPreviewRoute(AiProbe, LiwanApiCase):

    def setUp(self):
        super().setUp()
        self._install_probe()
        self._grant_ai_use(self.employee)
        self.granted = {READ_CAP, WRITE_CAP, CREATE_CAP}
        self.authenticate('api_emp', 'api_emp_pass_123')

    def test_a_write_and_a_draft_tool_answer_their_sentence(self):
        rename = self.api('POST', PATH, RENAME)
        self.assertEqual(rename.status_code, 200, rename.text)
        self.assertEqual(rename.json(), {'summary': {
            'ar': 'سأعيد تسمية الشيء رقم 7 إلى «Spare»', 'en': 'I will rename thing #7 to "Spare"',
        }})
        self.assertEqual(self.api('POST', PATH, DRAFT).json(), {'summary': {
            'ar': 'مسودة شيء باسم «Spare»', 'en': 'Thing draft named "Spare"',
        }})

    def test_the_catalog_never_serializes_the_preview(self):
        for tool in self.api('GET', '/api/v1/ai/tools').json()['items']:
            self.assertNotIn('preview', tool)

    def test_a_tool_the_caller_is_not_offered_is_not_found(self):
        refusals = (
            {**RENAME, 'tool': 'probe.list_things', 'input': {}},  # a read tool has no preview
            {**RENAME, 'tool': 'probe.no_such_tool'},
            {**RENAME, 'tool': 'ai.apply_setting', 'input': {'key': 'ai.external_send', 'value': 'approve', 'expected': 'approve'}},
            {**RENAME, 'mode': 'setup'},  # the probe tools are offered in an ordinary conversation only
            {**RENAME, 'mode': 'help'},
        )
        for body in refusals:
            response = self.api('POST', PATH, body)
            self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'), body)
        self.granted = {READ_CAP, CREATE_CAP}
        self.assertEqual(self.api('POST', PATH, RENAME).status_code, 404)
        self.assertEqual(self.api('POST', PATH, DRAFT).status_code, 200)

    def test_a_tool_whose_feature_is_off_is_not_found(self):
        set_probe_feature(self, enabled=False)
        self.assertEqual(self.api('POST', PATH, RENAME).status_code, 404)

    def test_a_malformed_request_is_an_invalid_422_naming_its_field(self):
        cases = (
            ({'input': {}}, 'tool'),
            ({**RENAME, 'tool': 5}, 'tool'),
            ({'tool': 'probe.rename_thing'}, 'input'),
            ({**RENAME, 'input': ['thing_id']}, 'input'),
            ({**RENAME, 'mode': 'shout'}, 'mode'),
            ({**RENAME, 'mode': []}, 'mode'),
            ({**RENAME, 'mode': {}}, 'mode'),
            ({**RENAME, 'mode': 5}, 'mode'),
            ({**RENAME, 'extra': 1}, 'extra'),
            ({**RENAME, 'input': {'thing_id': 7}}, 'input.name'),
            ({**RENAME, 'input': {'thing_id': '7', 'name': 'x'}}, 'input.thing_id'),
            ({**RENAME, 'input': {'thing_id': True, 'name': 'x'}}, 'input.thing_id'),
            ({**RENAME, 'input': {'thing_id': 7, 'name': 'x', 'force': True}}, 'input.force'),
        )
        for body, field in cases:
            response = self.api('POST', PATH, body)
            self.assertEqual((response.status_code, response.json().get('field')), (422, field), body)

    def test_the_assistant_feature_off_refuses_like_the_catalog(self):
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**(profile.features or {}), 'ai.enabled': False, 'ai.knowledge': False},
            'retained_read_features': [k for k in (profile.retained_read_features or []) if k != 'ai.enabled'],
        })
        response = self.api('POST', PATH, RENAME)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['details'], {'reason': 'feature', 'feature': 'ai.enabled'})

    def test_anonymous_is_rejected(self):
        self.logout()
        response = self.api('POST', PATH, RENAME)
        self.assertIn(response.status_code, (401, 403, 404))
        self.assertNotIn(b'Spare', response.content)

    def test_a_preview_that_returns_another_shape_is_a_server_defect(self):
        registry = type(self.env['liwan.ai.tool.registry'])
        self.patch(registry, '_liwan_probe_preview_rename', lambda model, tool_input: {'ar': 'x'})
        response = self.api('POST', PATH, RENAME)
        self.assertEqual((response.status_code, response.json()['code']), (500, 'internal'))


@tagged('post_install', '-at_install', 'liwan')
class TestToolInputCheck(AiProbe, LiwanApiCase):
    """The schema keywords the registered tools use."""

    def _refused(self, schema, value):
        with self.assertRaises(ApiError) as caught:
            check_input(schema, value)
        self.assertEqual((caught.exception.status, caught.exception.code), (422, 'invalid'))

    def test_every_keyword_of_the_schemas_is_enforced(self):
        check_input({'type': ['string', 'integer', 'boolean']}, False)
        check_input({'type': 'string', 'maxLength': 3, 'minLength': 1, 'pattern': r'^\d+$'}, '123')
        for schema, value in (
            ({'type': ['string', 'integer']}, True),
            ({'type': 'integer'}, 1.5),
            ({'type': 'string', 'minLength': 1}, ''),
            ({'type': 'string', 'maxLength': 2}, 'abc'),
            ({'type': 'string', 'pattern': r'^\d{4}$'}, '12-3'),
            ({'type': 'integer', 'minimum': 1}, 0),
            ({'type': 'integer', 'maximum': 50}, 51),
            ({'enum': ['a', 'b']}, 'c'),
            ({'type': 'array', 'items': {'type': 'integer'}}, [1, 'x']),
            ({'type': 'object', 'properties': {}, 'additionalProperties': False}, {'x': 1}),
            ({'type': 'object', 'properties': {'a': {}}, 'required': ['a']}, {}),
        ):
            self._refused(schema, value)


@tagged('post_install', '-at_install', 'liwan')
class TestClipText(AiProbe, LiwanApiCase):
    """What a confirmation sentence may quote of a record's text."""

    def test_the_text_is_one_isolated_line(self):
        self.assertEqual(clip_text('  two \n lines\t here '), f'{ISOLATE_START}two lines here{ISOLATE_END}')
        self.assertEqual(clip_text(42), f'{ISOLATE_START}42{ISOLATE_END}')

    def test_nothing_visible_gives_an_empty_text(self):
        for text in ('', '   ', '\u200b', '\u202e', '\u2066\u2069', '\ufeff\u200b\u200d', '\x00\x07', '\u200c',
                     '\u3164', '\u115f\u1160', '\uffa0 \u2800', '\u034f', ' \u3164\u200b\u034f '):
            self.assertEqual(clip_text(text), '', repr(text))

    def test_blank_looking_fillers_are_dropped_wherever_they_stand(self):
        self.assertEqual(clip_text('a\u3164b\u2800c\u034fd\u115fe\u1160f\uffa0g'), f'{ISOLATE_START}abcdefg{ISOLATE_END}')

    def test_control_and_format_characters_are_dropped(self):
        self.assertEqual(clip_text('a\u202eb\u2067c\u200bd\ufeffe\x07f'), f'{ISOLATE_START}abcdef{ISOLATE_END}')

    def test_a_joiner_stays_only_between_two_letters(self):
        self.assertEqual(clip_text('می\u200cخواهم'), f'{ISOLATE_START}می\u200cخواهم{ISOLATE_END}')
        self.assertEqual(clip_text('\u200cab'), f'{ISOLATE_START}ab{ISOLATE_END}')
        self.assertEqual(clip_text('ab\u200d'), f'{ISOLATE_START}ab{ISOLATE_END}')
        self.assertEqual(clip_text('a \u200c b'), f'{ISOLATE_START}a b{ISOLATE_END}')
        self.assertEqual(clip_text('1\u200d2'), f'{ISOLATE_START}12{ISOLATE_END}')

    def test_the_quotes_of_the_sentences_cannot_be_closed_by_the_value(self):
        text = clip_text('a» b« c" d')
        self.assertEqual(text, f'{ISOLATE_START}a› b‹ c″ d{ISOLATE_END}')
        self.assertFalse({'«', '»', '"'} & set(text))

    def test_the_cut_counts_the_text_and_not_the_isolates(self):
        full = 'x' * 80
        self.assertEqual(clip_text(full), f'{ISOLATE_START}{full}{ISOLATE_END}')
        cut = clip_text('x' * 81)
        self.assertEqual(cut, f'{ISOLATE_START}{"x" * 79}…{ISOLATE_END}')
        self.assertEqual(len(cut.strip(ISOLATE_START + ISOLATE_END)), 80)
        # Characters that are dropped never count against the limit.
        self.assertEqual(clip_text('\u200b' * 200 + full), f'{ISOLATE_START}{full}{ISOLATE_END}')
