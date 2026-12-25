# Part of Odoo. See LICENSE file for full copyright and licensing details.
import io
import urllib.error

from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import (
    CALL_SHAPE,
    MANAGER_PASSWORD,
    PARTNER_NUMBER,
    PHONE_USER_PASSWORD,
    LiwanTelephonyCase,
    LiwanTelephonyEventsCase,
    set_feature,
)
from odoo.addons.liwan_api.tests.common import OPERATOR_CONTEXT
from odoo.addons.liwan_customers.models.access_service import CUSTOMERS_READ
from odoo.addons.liwan_telephony.controllers.telephony_calls import LOOKUP_CALLS
from odoo.addons.liwan_telephony.controllers.telephony_recordings import NO_RECORDING
from odoo.addons.liwan_telephony.models.agent_client import (
    AGENT_NOT_CONFIGURED,
    AGENT_UNREACHABLE,
)
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    RECORDING_FEATURE,
)

CALLS = '/api/v1/telephony/calls'
LOOKUP = '/api/v1/telephony/lookup'
SESSION = '/api/v1/telephony/session'
# Where api_handler logs a traceback of a controller it had to turn into a 500.
API_LOGGER = 'odoo.addons.liwan_api.controllers.common'


def assert_refused(test, result, status, code, field=None):
    body = result.json()
    test.assertEqual((result.status_code, body['code']), (status, code), result.text)
    test.assertEqual(body.get('field'), field, result.text)
    return body


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyCalls(LiwanTelephonyCase):

    def setUp(self):
        super().setUp()
        set_feature(self, EVENTS_FEATURE)
        set_feature(self, RECORDING_FEATURE)
        self.sign_in(self.manager, MANAGER_PASSWORD)

    def create_call(self, linkedid, **values):
        return self.env['liwan.telephony.call'].create({
            'linkedid': linkedid, 'direction': 'out', 'state': 'ended', 'remote_number': '+966500000001',
            'started_at': '2026-11-26 10:00:00', 'answered_at': '2026-11-26 10:00:03',
            'ended_at': '2026-11-26 10:01:00', **values,
        })

    def create_call_in(self, company, linkedid, user, **values):
        """A call of ``company``, owned by ``user``, created outside the session's current company."""
        return self.env['liwan.telephony.call'].with_company(company).create({
            'linkedid': linkedid, 'direction': 'out', 'state': 'ended', 'remote_number': '+966511111111',
            'user_id': user.id, 'company_id': company.id,
            'started_at': '2026-11-26 10:00:00', 'ended_at': '2026-11-26 10:01:00', **values,
        })

    def new_company(self, name):
        return self.env['res.company'].sudo().create({'name': name})

    def new_telephony_user(self, login, home, *memberships):
        """A person whose home company is ``home`` and who belongs to every company in ``memberships``."""
        user = new_test_user(
            self.env, login=login, password=PHONE_USER_PASSWORD, name=login,
            groups='liwan_core.group_employee', company_id=home.id,
        )
        user.company_ids = [Command.set([company.id for company in memberships])]
        return user

    def assign_roles(self, user, *grants):
        """Grant the ``(role, company)`` pairs to ``user``; returns the created assignment rows."""
        return self.env['liwan.access.assignment'].sudo().create([
            {'user_id': user.id, 'role_id': role.id, 'company_id': company.id}
            for role, company in grants
        ])

    def two_company_reader(self, login):
        """A caller who reads the whole log in the main company and only uses the phone in an independent one.

        ``colleague`` works only in the second company and owns the call it must keep hidden from the caller. The
        second company is independent (no ``parent_id``), so a grant in the main company never reaches it by
        inheritance: only the capability group Odoo unions across the caller's companies can widen the rows.
        """
        company = self.new_company('Independent company')
        caller = self.new_telephony_user(login, company, self.company, company)
        colleague = self.new_telephony_user(f'{login}_colleague', company, company)
        self.assign_roles(
            caller,
            (self.env.ref('liwan_telephony.role_telephony_manager'), self.company),
            (self.env.ref('liwan_core.role_employee'), company),
        )
        self.assign_roles(colleague, (self.env.ref('liwan_core.role_employee'), company))
        return company, caller, colleague

    def grant_use_and_listen(self, user, company):
        """Add the listening capability in ``company`` without the whole-log capability."""
        permissions = self.env['liwan.access.permission'].search([
            ('key', 'in', ['telephony.use', 'telephony.recordings.listen']),
        ])
        role = self.env['liwan.access.role'].with_company(company).create({
            'key': 'telephony_use_and_listen', 'name_ar': 'مستمع المكالمات', 'name_en': 'Call listener',
            'type': 'custom', 'permission_ids': [Command.set(permissions.ids)],
        })
        return self.assign_roles(user, (role, company))

    def call_item(self, call_id):
        """The call as the lookup card lists it: the list item, which carries no ``canListen``."""
        body = self.api('GET', f'{CALLS}/{call_id}').json()
        return {key: value for key, value in body.items() if key != 'canListen'}

    def test_the_detail_is_the_target_shape_with_can_listen(self):
        body = self.api('GET', f'{CALLS}/{self.call.id}').json()
        self.assertEqual(set(body), CALL_SHAPE | {'canListen'})
        self.assertEqual(body, {
            'id': self.call.id, 'linkedid': '1764049999.1', 'direction': 'in', 'state': 'answered',
            'remoteNumber': PARTNER_NUMBER,
            'partner': {'id': self.partner.id, 'name': self.partner.display_name},
            'user': {'id': self.manager.id, 'name': self.manager.name},
            'extension': {'id': self.extension.id, 'name': '1001'},
            'startedAt': '2026-11-25T09:00:00Z', 'answeredAt': '2026-11-25T09:00:05Z',
            'endedAt': '2026-11-25T09:02:05Z', 'durationSeconds': 125, 'recordingState': 'none',
            'companyId': self.company.id, 'line': None, 'queue': None, 'waitSeconds': None, 'abandoned': False,
            'canListen': True,
        })
        result = self.api('GET', f'{CALLS}/999999999')
        self.assertEqual((result.status_code, result.json()['code']), (404, 'not_found'))

    def test_the_list_reads_its_filters_from_the_query_string(self):
        other = self.create_call('1764050000.2', state='failed', started_at='2026-11-24 08:00:00')
        listed = self.api('GET', CALLS).json()
        self.assertEqual(set(listed), {'items', 'total'})
        self.assertEqual([item['linkedid'] for item in listed['items']], ['1764049999.1', '1764050000.2'])
        self.assertEqual(set(listed['items'][0]), CALL_SHAPE)
        self.assertEqual(listed['total'], 2)
        page = self.api('GET', f'{CALLS}?limit=1&offset=1').json()
        self.assertEqual(([item['id'] for item in page['items']], page['total']), ([other.id], 2))
        self.assertEqual(self.api('GET', f'{CALLS}?direction=in').json()['total'], 1)
        self.assertEqual(self.api('GET', f'{CALLS}?state=failed').json()['items'][0]['id'], other.id)
        self.assertEqual(self.api('GET', f'{CALLS}?state=ringing').json()['total'], 0)
        self.assertEqual(self.api('GET', f'{CALLS}?state=rejected').json()['total'], 0)
        self.assertEqual(self.api('GET', f'{CALLS}?user_id={self.manager.id}').json()['items'][0]['id'], self.call.id)
        for query, field in (
            ('direction=sideways', 'direction'), ('state=talking', 'state'),
            ('user_id=abc', 'user_id'), ('user_id=0', 'user_id'), ('lineId=abc', 'lineId'), ('queueId=0', 'queueId'),
            ('abandoned=yes', 'abandoned'),
        ):
            assert_refused(self, self.api('GET', f'{CALLS}?{query}'), 422, 'invalid', field)

    def test_the_list_filters_by_line_queue_and_abandonment_and_names_them(self):
        queue = self.env['liwan.telephony.queue'].create({'name': 'Sales queue', 'number': '7001'})
        queued = self.create_call(
            '1764050000.5', direction='in', line_id=self.line.id, queue_id=queue.id, wait_seconds=9, abandoned=True,
        )
        for query in (f'lineId={self.line.id}', f'queueId={queue.id}', 'abandoned=true'):
            listed = self.api('GET', f'{CALLS}?{query}').json()
            self.assertEqual(([item['id'] for item in listed['items']], listed['total']), ([queued.id], 1), query)
        item = listed['items'][0]
        self.assertEqual(
            (item['line'], item['queue'], item['waitSeconds'], item['abandoned']),
            ({'id': self.line.id, 'name': 'Main trunk'}, {'id': queue.id, 'name': 'Sales queue'}, 9, True),
        )
        others = self.api('GET', f'{CALLS}?abandoned=false').json()
        self.assertEqual([other['id'] for other in others['items']], [self.call.id])
        # The wait is reported when the call is over: until then it is unknown, not zero.
        queued.write({'state': 'answered', 'wait_seconds': False})
        self.assertIsNone(self.api('GET', f'{CALLS}/{queued.id}').json()['waitSeconds'])

    def test_a_use_only_user_sees_their_own_calls_and_a_manager_sees_all(self):
        mine = self.create_call('1764050000.3', state='missed', user_id=self.phone_user.id)
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        listed = self.api('GET', CALLS).json()
        self.assertEqual(([item['id'] for item in listed['items']], listed['total']), ([mine.id], 1))
        # A colleague's call answers exactly like a missing one.
        hidden = self.api('GET', f'{CALLS}/{self.call.id}')
        self.assertEqual((hidden.status_code, hidden.content), (404, self.api('GET', f'{CALLS}/999999999').content))
        self.assertEqual(self.api('GET', f'{CALLS}?user_id={self.manager.id}').json()['total'], 0)
        self.sign_in(self.manager, MANAGER_PASSWORD)
        self.assertEqual(self.api('GET', CALLS).json()['total'], 2)
        self.assertEqual(self.api('GET', f'{CALLS}/{mine.id}').status_code, 200)
        self.authenticate('telephony_outsider', 'telephony_outsider_pass_123')
        assert_refused(self, self.api('GET', CALLS), 403, 'forbidden')

    def test_read_all_in_one_company_does_not_expose_another_company_calls(self):
        """A capability held in one company never admits another company's call rows.

        Odoo unions a user's capability groups across every company the user belongs to, so the group behind
        ``telephony.calls.read_all`` is held globally once one company grants it. Working in an independent company
        where the caller only uses the phone and listens, the other user's call must stay absent from the list, the
        count, the detail route and the recording lookup. A holder of the capability in that company reads the same
        row, which proves it exists and is only hidden from the caller.
        """
        company, caller, colleague = self.two_company_reader('telephony_scope_caller')
        self.grant_use_and_listen(caller, company)
        other = self.create_call_in(company, '1764110000.1', colleague, recording_state='available')
        self.set_agent()
        self.patch_agent(lambda method, url, payload, headers: {
            'url': 'https://recordings.test/scope.wav', 'expiresInSeconds': 60,
        })
        access = self.env['liwan.access.service']
        self.assertTrue(access._liwan_has_capability(caller, 'telephony.calls.read_all', company=self.company))
        self.assertFalse(access._liwan_has_capability(caller, 'telephony.calls.read_all', company=company))
        self.sign_in(caller, PHONE_USER_PASSWORD)
        listed = self.api('GET', CALLS).json()
        self.assertEqual(([item['id'] for item in listed['items']], listed['total']), ([], 0))
        hidden = self.api('GET', f'{CALLS}/{other.id}')
        self.assertEqual((hidden.status_code, hidden.json()['code']), (404, 'not_found'), hidden.text)
        recording = self.api('GET', f'{CALLS}/{other.id}/recording')
        self.assertEqual((recording.status_code, recording.json()['code']), (404, 'not_found'), recording.text)
        # The capability held in the second company does read it: the row is hidden from this caller, not missing.
        self.env['liwan.access.service']._liwan_replace_assignments(caller, [
            {'role_id': self.env.ref('liwan_telephony.role_telephony_manager').id, 'company_id': company.id},
        ])
        self.sign_in(caller, PHONE_USER_PASSWORD)
        self.assertEqual([item['id'] for item in self.api('GET', CALLS).json()['items']], [other.id])
        self.assertEqual(self.api('GET', f'{CALLS}/{other.id}').status_code, 200)

    def test_the_own_call_still_shows_without_the_capability(self):
        """The capability held elsewhere never replaces the own-call rule: the caller's own call stays visible."""
        company, caller, _colleague = self.two_company_reader('telephony_own_caller')
        own = self.create_call_in(company, '1764110000.2', caller)
        self.sign_in(caller, PHONE_USER_PASSWORD)
        listed = self.api('GET', CALLS).json()
        self.assertEqual(([item['id'] for item in listed['items']], listed['total']), ([own.id], 1))
        self.assertEqual(self.api('GET', f'{CALLS}/{own.id}').status_code, 200)

    def test_revoking_read_all_hides_the_other_users_calls(self):
        """Revoking the capability in the working company hides the other user's call, whatever is held elsewhere."""
        company, caller, colleague = self.two_company_reader('telephony_revoke_caller')
        other = self.create_call_in(company, '1764110000.5', colleague)
        own = self.create_call_in(company, '1764110000.6', caller)
        manager_b = self.assign_roles(caller, (self.env.ref('liwan_telephony.role_telephony_manager'), company))
        manager_b.unlink()
        self.sign_in(caller, PHONE_USER_PASSWORD)
        listed = self.api('GET', CALLS).json()
        self.assertEqual(([item['id'] for item in listed['items']], listed['total']), ([own.id], 1))
        hidden = self.api('GET', f'{CALLS}/{other.id}')
        self.assertEqual((hidden.status_code, hidden.json()['code']), (404, 'not_found'), hidden.text)
        self.assertEqual(self.api('GET', f'{CALLS}/{own.id}').status_code, 200)

    def test_the_lookup_matches_the_normalized_number(self):
        national = self.api('GET', f'{LOOKUP}?number=0500000000')
        self.assertEqual(national.status_code, 200, national.text)
        self.assertEqual(national.json(), {
            'number': PARTNER_NUMBER,
            'partner': {
                'id': self.partner.id, 'name': self.partner.display_name, 'isCompany': True, 'company': None,
            },
            'calls': [self.call_item(self.call.id)],
        })
        unknown = self.api('GET', f'{LOOKUP}?number=%2B966511111111').json()
        self.assertEqual((unknown['number'], unknown['partner'], unknown['calls']), ('+966511111111', None, []))
        for index in range(LOOKUP_CALLS + 1):
            self.create_call(f'1764060000.{index}', remote_number='+966511111111', direction='in',
                             state='answered', user_id=self.manager.id,
                             started_at=f'2026-12-01 10:0{index}:00', ended_at=f'2026-12-01 10:0{index}:30')
        history = self.api('GET', f'{LOOKUP}?number=%2B966511111111').json()['calls']
        self.assertEqual([call['linkedid'] for call in history], [f'1764060000.{index}' for index in range(5, 0, -1)])
        # Record a rich lookup response with both a matched partner and five calls so the live fixture covers
        # TelephonyLookupPartnerSchema alongside TelephonyCallSchema.
        for index in range(LOOKUP_CALLS):
            self.create_call(
                f'1764070000.{index}', remote_number=PARTNER_NUMBER, direction='in', state='answered',
                partner_id=self.partner.id, extension_id=self.extension.id, user_id=self.manager.id,
                started_at=f'2026-12-02 10:0{index}:00', ended_at=f'2026-12-02 10:0{index}:30',
            )
        rich = self.api('GET', f'{LOOKUP}?number=0500000000').json()
        self.assertEqual(rich['partner']['id'], self.partner.id)
        self.assertEqual(len(rich['calls']), LOOKUP_CALLS)
        assert_refused(self, self.api('GET', LOOKUP), 422, 'invalid', 'number')
        assert_refused(self, self.api('GET', f'{LOOKUP}?number='), 422, 'invalid', 'number')
        assert_refused(self, self.api('GET', f'{LOOKUP}?number=abc'), 422, 'invalid', 'number')

    def test_the_lookup_names_the_customer_only_when_exactly_one_matches(self):
        for reason, number in self.create_numbers_naming_nobody().items():
            with self.subTest(reason=reason):
                card = self.api('GET', f'{LOOKUP}?number=%2B{number[1:]}')
                self.assertEqual((card.status_code, card.json()), (200, {'number': number, 'partner': None, 'calls': []}))
        # A contact that is no customer does not hide the one customer who has the number.
        self.env['res.partner'].create({'name': 'Supplier', 'phone': PARTNER_NUMBER})
        self.assertEqual(self.api('GET', f'{LOOKUP}?number=0500000000').json()['partner']['id'], self.partner.id)

    def test_the_lookup_reads_a_national_number_in_the_companys_country(self):
        self.company.country_id = self.env.ref('base.sa')
        self.env['liwan.customers.settings']._liwan_current().phone_country_id = self.env.ref('base.ae')
        card = self.api('GET', f'{LOOKUP}?number=0500000000').json()
        self.assertEqual((card['number'], card['partner']['id']), (PARTNER_NUMBER, self.partner.id))

    def test_a_use_only_user_reads_no_customer_name_and_a_customers_reader_does(self):
        """The number, the call and its times are the telephony log's own; the customer behind the number is the
        customers application's, so it is named only for a holder of ``customers.read``."""
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        mine = self.create_call(
            '1764050000.4', user_id=self.phone_user.id, remote_number=PARTNER_NUMBER, partner_id=self.partner.id,
        )
        detail = self.api('GET', f'{CALLS}/{mine.id}').json()
        self.assertEqual((detail['remoteNumber'], detail['partner']), (PARTNER_NUMBER, None))
        self.assertIsNone(self.api('GET', CALLS).json()['items'][0]['partner'])
        # The manager holds customers.read, so the same call names the customer there.
        self.sign_in(self.manager, MANAGER_PASSWORD)
        self.assertEqual(self.api('GET', f'{CALLS}/{mine.id}').json()['partner'], {
            'id': self.partner.id, 'name': self.partner.name,
        })

    def test_the_lookup_needs_customers_read_and_names_the_customer_for_its_holder(self):
        """The caller card is the customers application's surface, so ``customers.read`` gates it whole: without it the
        answer is 403 ``forbidden`` with no customer, no call and no number, never a quieter card."""
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        refused = self.api('GET', f'{LOOKUP}?number=0500000000')
        assert_refused(self, refused, 403, 'forbidden')
        self.assertNotIn(self.partner.name, refused.text)
        self.assertNotIn(PARTNER_NUMBER, refused.text)
        self.sign_in(self.manager, MANAGER_PASSWORD)
        card = self.api('GET', f'{LOOKUP}?number=0500000000')
        self.assertEqual(card.status_code, 200, card.text)
        self.assertEqual(card.json()['partner'], {
            'id': self.partner.id, 'name': self.partner.name, 'isCompany': True, 'company': None,
        })

    def test_a_picker_grant_of_another_application_names_no_customer_in_the_call_log(self):
        """``_liwan_can_pick`` accepts another application's picker grant (``crm.leads.work``) so that application's own
        action may resolve a customer; naming a customer in this application's call log and card needs
        ``customers.read`` itself, and anything else is answered with no customer."""
        self.patch(type(self.env['liwan.customers.service']), '_liwan_can_pick', lambda service: True)
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        mine = self.create_call(
            '1764050000.7', user_id=self.phone_user.id, remote_number=PARTNER_NUMBER, partner_id=self.partner.id,
        )
        self.assertIsNone(self.api('GET', f'{CALLS}/{mine.id}').json()['partner'])
        self.assertIsNone(self.api('GET', CALLS).json()['items'][0]['partner'])
        refused = self.api('GET', f'{LOOKUP}?number=0500000000')
        assert_refused(self, refused, 403, 'forbidden')
        self.assertNotIn(self.partner.name, refused.text)

    def test_the_lookup_needs_both_capabilities_in_the_current_company(self):
        """A grant held in a descendant branch does not open the card of the parent session.

        ``requires_capability`` admits a branch grant, which is what lets an application work across the companies it
        is granted in; the card serves the one company the session works in, so ``telephony.use`` and
        ``customers.read`` are checked there and a grant elsewhere is refused.
        """
        branch = self.env['res.company'].create({'name': 'Riyadh branch', 'parent_id': self.company.id})
        user = new_test_user(
            self.env, login='telephony_parent_session', password=PHONE_USER_PASSWORD,
            name='Parent session', groups='liwan_core.group_employee', company_id=self.company.id,
        )
        user.company_ids = [Command.set([self.company.id, branch.id])]
        reader = self.env['liwan.access.role'].create({
            'key': 'branch_customers_reader', 'name_ar': 'قارئ عملاء الفرع', 'name_en': 'Branch customers reader',
            'type': 'built_in',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', '=', CUSTOMERS_READ),
            ]).ids)],
        })
        self.env['liwan.access.assignment'].create([
            {'user_id': user.id, 'role_id': self.env.ref('liwan_telephony.role_telephony_manager').id,
             'company_id': branch.id},
            {'user_id': user.id, 'role_id': reader.id, 'company_id': branch.id},
        ])
        access = self.env['liwan.access.service']
        for key in ('telephony.use', CUSTOMERS_READ):
            self.assertTrue(access._liwan_has_capability(user, key, company=branch), key)
            self.assertFalse(access._liwan_has_capability(user, key, company=self.company), key)
        self.sign_in(user, PHONE_USER_PASSWORD)
        refused = self.api('GET', f'{LOOKUP}?number=0500000000')
        assert_refused(self, refused, 403, 'forbidden')
        self.assertNotIn(self.partner.name, refused.text)
        self.assertNotIn(PARTNER_NUMBER, refused.text)

    def test_a_contact_of_a_company_is_named_the_same_on_the_card_and_the_call(self):
        """One partner has one name on the surfaces of this application: the customers service's linked-customer name,
        not the complete name that appends its company, which the card already carries as its own field."""
        contact = self.env['res.partner'].create({
            'name': 'Sara Contact', 'type': 'contact', 'parent_id': self.partner.id, 'phone': '+966500000001',
            'liwan_party': True,
        })
        # A contact of a company is exactly the case where the two names differ.
        self.assertNotEqual(contact.display_name, contact.name)
        mine = self.create_call('1764050000.6', remote_number='+966500000001', partner_id=contact.id)
        card = self.api('GET', f'{LOOKUP}?number=0500000001').json()
        self.assertEqual(card['partner'], {
            'id': contact.id, 'name': contact.name, 'isCompany': False, 'company': None,
        })
        self.assertEqual(self.api('GET', f'{CALLS}/{mine.id}').json()['partner'], {
            'id': contact.id, 'name': contact.name,
        })

    def test_a_call_without_a_start_time_sorts_last(self):
        """A call Odoo never saw start has no start time: it belongs after the dated calls, not in front of them."""
        undated = self.create_call('1764050000.5', started_at=False)
        listed = self.api('GET', CALLS).json()['items']
        self.assertEqual([item['id'] for item in listed], [self.call.id, undated.id])
        self.assertIsNone(listed[-1]['startedAt'])

    def test_a_closed_feature_answers_403(self):
        set_feature(self, EVENTS_FEATURE, False)
        for path in (
            CALLS, f'{CALLS}/{self.call.id}', f'{LOOKUP}?number=%2B966500000000', f'{CALLS}/{self.call.id}/recording',
        ):
            result = self.api('GET', path)
            self.assertEqual((result.status_code, result.json()['code']), (403, 'feature_not_included'), path)

    def test_the_recording_sub_feature_off_answers_403_and_can_listen_is_false(self):
        self.call.write({'recording_state': 'available', 'state': 'ended'})
        set_feature(self, RECORDING_FEATURE, False)
        assert_refused(self, self.api('GET', f'{CALLS}/{self.call.id}/recording'), 403, 'feature_not_included')
        self.assertFalse(self.api('GET', f'{CALLS}/{self.call.id}').json()['canListen'])

    def test_the_recording_link_needs_the_listen_capability_and_a_visible_call(self):
        self.call.write({'recording_state': 'available', 'state': 'ended'})
        link = f'{CALLS}/{self.call.id}/recording'
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        assert_refused(self, self.api('GET', link), 403, 'forbidden')
        self.authenticate('telephony_outsider', 'telephony_outsider_pass_123')
        assert_refused(self, self.api('GET', link), 403, 'forbidden')
        # Listening is its own capability: with it, a call the own-calls rule hides is still not-found.
        permissions = self.env['liwan.access.permission'].search([
            ('key', 'in', ['telephony.use', 'telephony.recordings.listen']),
        ])
        listener = self.env['liwan.access.role'].create({
            'key': 'telephony_listener', 'name_ar': 'Listener', 'name_en': 'Listener', 'type': 'custom',
            'company_id': self.company.id, 'permission_ids': [Command.set(permissions.ids)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(self.phone_user, [
            {'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.company.id},
            {'role_id': listener.id, 'company_id': self.company.id},
        ])
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        hidden = self.api('GET', link)
        self.assertEqual((hidden.status_code, hidden.json()['code']), (404, 'not_found'), hidden.text)

    def test_a_listen_grant_in_another_company_never_opens_own_recordings_here(self):
        company, caller, _colleague = self.two_company_reader('telephony_other_listen')
        own = self.create_call_in(company, '1764110000.11', caller, recording_state='available')
        self.sign_in(caller, PHONE_USER_PASSWORD)
        detail = self.api('GET', f'{CALLS}/{own.id}').json()
        self.assertFalse(detail['canListen'])
        self.assertEqual(detail['recordingState'], 'none')
        assert_refused(self, self.api('GET', f'{CALLS}/{own.id}/recording'), 403, 'forbidden')

    def test_the_agent_failures_answer_fixed_messages(self):
        self.call.write({'recording_state': 'available', 'state': 'ended'})
        link = f'{CALLS}/{self.call.id}/recording'
        unconfigured = self.api('GET', link)
        assert_refused(self, unconfigured, 503, 'unavailable')
        self.assertEqual(unconfigured.json()['message'], AGENT_NOT_CONFIGURED)
        self.set_agent()

        def failing(method, url, payload, headers):
            message = 'secret-host-internal: refused'
            raise urllib.error.URLError(message)

        self.patch_agent(failing)
        with self.assertNoLogs(API_LOGGER, 'ERROR'):
            failed = self.api('GET', link)
        assert_refused(self, failed, 503, 'unavailable')
        self.assertEqual(failed.json()['message'], AGENT_UNREACHABLE)
        self.assertNotIn('secret-host-internal', failed.text)
        self.patch_agent(lambda method, url, payload, headers: {'link': 'https://x'})
        assert_refused(self, self.api('GET', link), 502, 'bad_gateway')
        for bad_reply in (
            {'url': 'javascript:alert(1)', 'expiresInSeconds': 60},
            {'url': 'ftp://recordings.test/a.wav', 'expiresInSeconds': 60},
            {'url': 'https://', 'expiresInSeconds': 60},
            {'url': '', 'expiresInSeconds': 60},
            {'url': 'https://recordings.test/a.wav'},
            {'url': 'https://recordings.test/a.wav', 'expiresInSeconds': 0},
            {'url': 'https://recordings.test/a.wav', 'expiresInSeconds': 61},
            {'url': 'https://recordings.test/a.wav', 'expiresInSeconds': True},
            {'url': 'https://recordings.test/a.wav', 'expiresInSeconds': '60'},
        ):
            self.patch_agent(lambda method, url, payload, headers, reply=bad_reply: reply)
            assert_refused(self, self.api('GET', link), 502, 'bad_gateway')

        # Missing recording file on pbx-agent (HTTP 404) maps to 404 not_found with fixed message.
        def missing_recording(method, url, payload, headers):
            target = 'http://pbx-agent.internal/recordings/link'
            reason = 'Not Found'
            raise urllib.error.HTTPError(target, 404, reason, {}, io.BytesIO(b'missing file'))

        self.patch_agent(missing_recording)
        missing = self.api('GET', link)
        assert_refused(self, missing, 404, 'not_found')
        self.assertEqual(missing.json()['message'], NO_RECORDING)
        self.assertNotIn('missing file', missing.text)
        self.assertFalse(self.env['liwan.telephony.recording.access'].search([('call_id', '=', self.call.id)]))

        # Valid reply returns the actual expiresInSeconds from pbx-agent.
        self.patch_agent(lambda method, url, payload, headers: {
            'url': 'https://recordings.test/a.wav', 'expiresInSeconds': 25,
        })
        ok = self.api('GET', link)
        self.assertEqual((ok.status_code, ok.json()), (200, {
            'url': 'https://recordings.test/a.wav', 'expiresInSeconds': 25,
        }))

    def test_recording_link_works_in_read_only_modes_and_audit_is_immutable(self):
        self.call.write({'recording_state': 'available', 'state': 'ended'})
        self.set_agent()
        self.patch_agent(lambda method, url, payload, headers: {
            'url': 'https://recordings.test/ro.wav', 'expiresInSeconds': 45,
        })
        link = f'{CALLS}/{self.call.id}/recording'

        # 1. Read-only user with listen capability can still listen and record their own audit row.
        entitlement = self.env['liwan.entitlement.service']
        entitlement._liwan_apply_flags(self.manager, {'liwan_read_only': True})
        res_ro_user = self.api('GET', link)
        self.assertEqual((res_ro_user.status_code, res_ro_user.json()), (200, {
            'url': 'https://recordings.test/ro.wav', 'expiresInSeconds': 45,
        }))
        entitlement._liwan_apply_flags(self.manager, {'liwan_read_only': False})

        # 2. Payment-suspended tenant with read permission can still listen and record the audit row.
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'status': 'suspended', 'suspension_reason': 'non_payment',
        })
        self.assertEqual(entitlement._liwan_effective_state(), 'payment_suspended')
        res_suspended = self.api('GET', link)
        self.assertEqual(res_suspended.status_code, 200, res_suspended.text)
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({'status': 'active'})

        # 3. Audit rows are immutable: even a telephony manager cannot write or unlink them.
        audits = self.env['liwan.telephony.recording.access'].search([('call_id', '=', self.call.id)])
        self.assertEqual(len(audits), 2)
        with self.assertRaises(AccessError):
            audits[0].with_user(self.manager).write({'user_id': self.phone_user.id})
        with self.assertRaises(AccessError):
            audits[0].with_user(self.manager).unlink()

    def test_the_session_needs_an_extension_and_a_configured_agent(self):
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        self.assertEqual(self.api('POST', SESSION, json={}).status_code, 404)
        self.sign_in(self.manager, MANAGER_PASSWORD)
        unconfigured = self.api('POST', SESSION, json={})
        self.assertEqual((unconfigured.status_code, unconfigured.json()['message']), (503, AGENT_NOT_CONFIGURED))
        self.set_agent()
        self.patch_agent(lambda method, url, payload, headers: {'ws_url': '', 'password': 'x'})
        assert_refused(self, self.api('POST', SESSION, json={}), 502, 'bad_gateway')
        self.patch_agent(lambda method, url, payload, headers: {
            'ws_url': 'wss://pbx.test/ws', 'auth_username': '1001-auth', 'password': 'once',
            'ice_servers': [{'urls': 'turn:turn.test'}], 'expires_in_seconds': 90,
        })
        self.assertEqual(self.api('POST', SESSION, json={}).json(), {
            'wsUrl': 'wss://pbx.test/ws', 'extension': '1001', 'authUsername': '1001-auth', 'password': 'once',
            'iceServers': [{'urls': 'turn:turn.test'}], 'expiresInSeconds': 90,
        })


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyCallsMachineIdentity(LiwanTelephonyEventsCase):
    """The machine route keeps writing its call while a person's capability groups change."""

    def test_the_machine_identity_still_ingests_events(self):
        """An agent event still creates its call: the read scope of people never narrows the machine identity."""
        response = self.post_event(self.make_envelope('scope-machine-event'))
        self.assertEqual((response.status_code, response.json()['applied']), (200, True), response.text)
        call = self.env['liwan.telephony.call'].browse(response.json()['callId'])
        self.assertEqual((call.linkedid, call.company_id, call.state), ('1764049999.9', self.company, 'answered'))
