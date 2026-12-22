# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime, timedelta, timezone

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_ai.models import consent_text
from odoo.addons.liwan_ai.models.ai_audit import HELP_TRAIL_CONTEXT
from odoo.addons.liwan_ai.models.ai_consent import REVOCATION_CONTEXT
from odoo.addons.liwan_ai.models.ai_usage import USAGE_SERVICE_PATH
from odoo.addons.liwan_ai.models.help_agent import HELP_AGENT, HELP_TOOLS
from odoo.addons.liwan_ai.tests.common import (
    PROBE_AGENT,
    PROBE_TOOLS,
    READ_CAP,
    WRITE_CAP,
    AiProbe,
    create_knowledge_queue,
    usage_key,
)
from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_platform.models.read_only_guard import write_refusal

SIGNATURE = {'text_version': consent_text.CONSENT_VERSION, 'text_hash': consent_text.CONSENT_TEXT_HASH}


def message(kind, conversation_id='r_read_only_01'):
    return {
        'conversation_id': conversation_id, 'kind': kind, 'tool_name': None, 'input': None,
        'result': 'ok', 'http_status': None, 'draft': None, 'approved': None,
        # A row that starts a run names the billing it is about to run under; the tenant here is on the platform provider.
        **({'expected_billing': 'platform' if kind == 'message' else 'setup'} if kind in ('message', 'setup', 'help') else {}),
    }


@tagged('post_install', '-at_install', 'liwan')
class TestAiReadOnlyTenant(AiProbe, LiwanApiCase):
    """A tenant that may read but not write (expired, or suspended for non-payment) keeps the assistant's own reads: its
    conversation history, its own notes, the free help agent and the withdrawal of its AI consent. Everything that spends
    the paid assistant or changes the tenant's data stays refused.
    """

    def setUp(self):
        super().setUp()
        # The help agent beside the probe: the free run a read-only tenant keeps is its run.
        self._install_probe(tools=(*PROBE_TOOLS, *HELP_TOOLS), agents=(PROBE_AGENT, HELP_AGENT))
        self._grant_ai_use(self.employee)
        self.manager = new_test_user(
            self.env, login='ai_read_only_admin', password='ai_read_only_admin_pass_123', name='Huda',
            groups='liwan_core.group_employee,liwan_ai.group_cap_ai_use',
        )
        self._grant_ai_settings(self.manager)
        self.tenant_profile = self.env.ref('liwan_platform.tenant_profile')

    def _operator(self):
        return self.tenant_profile.sudo().with_context(**{OPERATOR_CONTEXT: True})

    def _suspend_for_non_payment(self):
        self._operator().write({'status': 'suspended', 'suspension_reason': 'non_payment'})

    def _expire(self):
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode='saas', entitlement_source='control_plane', valid_until=%s"
            " WHERE id=%s",
            [fields.Date.today() - timedelta(days=1), self.tenant_profile.id],
        )
        self.tenant_profile.invalidate_recordset()

    def _usage_probe(self):
        return self.url_open(
            USAGE_SERVICE_PATH, json={'items': []},
            headers={'Content-Type': 'application/json', 'Authorization': f'bearer {usage_key(self)}'},
        )

    def _as_manager(self):
        self.authenticate('ai_read_only_admin', 'ai_read_only_admin_pass_123')

    def test_an_active_tenant_keeps_every_path_open(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('GET', '/api/v1/ai/tools').status_code, 200)
        self.assertEqual(self.api('POST', '/api/v1/ai/audit', message('message', 'r_active_paid')).status_code, 200)
        self.assertEqual(self.api('POST', '/api/v1/ai/audit', message('help', 'r_active_help')).status_code, 200)
        self._as_manager()
        self.assertEqual(self.api('POST', '/api/v1/ai/consent', SIGNATURE).status_code, 200)
        self.assertEqual(self.api('POST', '/api/v1/ai/consent/revoke').status_code, 200)

    def test_a_read_only_tenant_reads_its_history_and_notes_catalog(self):
        self._suspend_for_non_payment()
        self.authenticate('api_emp', 'api_emp_pass_123')
        # What `runSession` and `ownNotes` ask for in apps/web before serving the history and the caller's own notes.
        catalog = self.api('GET', '/api/v1/ai/tools')
        self.assertEqual(catalog.status_code, 200, catalog.text)
        self.assertEqual(catalog.json()['total'], 0)
        self.assertEqual(self.api('GET', '/api/v1/ai/tools?mode=help').status_code, 200)
        mode = self.api('GET', '/api/v1/ai/conversations/r_kept_01/mode')
        self.assertEqual(mode.status_code, 200, mode.text)
        self.assertIsNone(mode.json()['mode'])

    def test_the_free_help_agent_starts_in_read_only(self):
        self._suspend_for_non_payment()
        self.authenticate('api_emp', 'api_emp_pass_123')
        started = self.api('POST', '/api/v1/ai/audit', message('help'))
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(self.env['liwan.ai.audit'].search_count([('kind', '=', 'help'), ('conversation_id', '=', 'r_read_only_01')]), 1)

    def test_the_help_row_returned_in_read_only_carries_no_pass_through_the_fence(self):
        # The help trail's pass covers the insert alone: the row handed back is the caller's ordinary one, so the fence
        # answers a later write through it like any other write of a read-only tenant.
        self._suspend_for_non_payment()
        row = self.env['liwan.ai.audit'].with_user(self.employee).create(message('help'))
        self.assertNotIn(HELP_TRAIL_CONTEXT, row.env.context)
        self.assertEqual(write_refusal(row, 'write', vals={'result': 'failed'}), 'tenant_read_only')

    def test_a_help_message_without_the_help_agent_is_refused_like_a_paid_one(self):
        # With the agent off for the caller the service would answer from the general coordinator: no free help run.
        self.env['liwan.ai.agent.setting'].create({'agent_key': HELP_AGENT['key'], 'enabled': False})
        self._suspend_for_non_payment()
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('GET', '/api/v1/ai/tools?mode=help').json()['total'], 0)
        refused = self.api('POST', '/api/v1/ai/audit', message('help', 'r_read_only_no_help'))
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'tenant_read_only'), refused.text)
        self.assertFalse(self.env['liwan.ai.audit'].search([]))

    def test_the_paid_assistant_and_the_setup_agent_stay_refused(self):
        self._suspend_for_non_payment()
        self.authenticate('api_emp', 'api_emp_pass_123')
        for kind in ('message', 'setup'):
            with self.subTest(kind=kind):
                refused = self.api('POST', '/api/v1/ai/audit', message(kind, conversation_id=f'r_read_only_{kind}'))
                self.assertEqual((refused.status_code, refused.json()['code']), (403, 'tenant_read_only'), refused.text)
        self.assertFalse(self.env['liwan.ai.audit'].search([]))

    def test_an_expired_tenant_keeps_the_same_reads(self):
        self._expire()
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('GET', '/api/v1/ai/tools').status_code, 200)
        self.assertEqual(self.api('POST', '/api/v1/ai/audit', message('help', 'r_expired_help')).status_code, 200)
        refused = self.api('POST', '/api/v1/ai/audit', message('message', conversation_id='r_read_only_paid'))
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'tenant_read_only'))

    def test_the_usage_recorder_still_answers_for_a_read_only_tenant(self):
        # The probe `web` sends before a run: the free help run's tokens must still be recordable.
        self._suspend_for_non_payment()
        response = self._usage_probe()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'items': [], 'total': 0})

    def test_ai_consent_can_be_withdrawn_in_read_only(self):
        self._as_manager()
        self.assertEqual(self.api('POST', '/api/v1/ai/consent', SIGNATURE).status_code, 200)
        consent = self.env['liwan.ai.consent']._liwan_valid_all()
        self.assertTrue(consent)
        self._suspend_for_non_payment()
        revoked = self.api('POST', '/api/v1/ai/consent/revoke')
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertFalse(self.env['liwan.ai.consent']._liwan_valid_all())
        self.assertTrue(consent.revoked_at)

    def test_the_help_agent_starts_under_a_packaged_assist_limit(self):
        # A plan that caps the free agents still serves them in read-only: the quota fence of the capped counter is the
        # platform's own bookkeeping and must pass the read-only fence with the run.
        profile = self.tenant_profile
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**(profile.features or {}), 'ai.assist.monthly': 5},
        })
        self._suspend_for_non_payment()
        self.authenticate('api_emp', 'api_emp_pass_123')
        before = profile.quota_revision
        started = self.api('POST', '/api/v1/ai/audit', message('help', 'r_read_only_capped'))
        self.assertEqual(started.status_code, 200, started.text)
        self.assertGreater(profile.quota_revision, before)

    def test_a_second_manager_withdraws_the_consent(self):
        # The acknowledgement is the tenant's, not the signer's: whoever manages AI settings withdraws it, in read-only too.
        second = new_test_user(
            self.env, login='ai_read_only_admin_2', password='ai_read_only_admin_2_pass_123', name='Mona',
            groups='liwan_core.group_employee,liwan_ai.group_cap_ai_use',
        )
        self._grant_ai_settings(second)
        self._as_manager()
        self.assertEqual(self.api('POST', '/api/v1/ai/consent', SIGNATURE).status_code, 200)
        self._suspend_for_non_payment()
        self.authenticate('ai_read_only_admin_2', 'ai_read_only_admin_2_pass_123')
        revoked = self.api('POST', '/api/v1/ai/consent/revoke')
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertFalse(self.env['liwan.ai.consent']._liwan_valid_all())

    def _report(self, conversation_id, turn_id, **item):
        return self.url_open(
            USAGE_SERVICE_PATH,
            json={
                'user_id': self.employee.id, 'user_company_id': self.employee.company_id.id,
                'items': [{
                    'conversation_id': conversation_id, 'turn_id': turn_id, 'call_id': '0f1e2d3c4b5a6978', 'kind': 'plan',
                    'capability': 'standard', 'billing': 'setup', 'provider': 'acme-ai', 'model': 'acme-large-1',
                    'outcome': 'ok', 'input_tokens': 12, 'output_tokens': 4, 'cost': 1, 'charge': None,
                    'called_at': datetime.now(timezone.utc).isoformat(), **item,
                }],
            },
            headers={'Content-Type': 'application/json', 'Authorization': f'bearer {usage_key(self)}'},
        )

    def test_the_usage_report_of_a_finished_help_run_is_recorded_in_read_only(self):
        # More than the empty probe: the free help run's own tokens must be written, not only acknowledged.
        self._suspend_for_non_payment()
        self.authenticate('api_emp', 'api_emp_pass_123')
        started = self.api('POST', '/api/v1/ai/audit', message('help', 'r_read_only_help'))
        self.assertEqual(started.status_code, 200, started.text)
        turn = started.json()['id']
        self.opener.cookies.clear()
        reported = self._report('r_read_only_help', turn)
        self.assertEqual(reported.status_code, 200, reported.text)
        self.assertEqual(self.env['liwan.ai.usage'].search_count([('conversation_id', '=', 'r_read_only_help')]), 1)
        # The help run proves a free call only: the same conversation billed to the paid package is no call it made.
        refused = self._report('r_read_only_help', turn, call_id='1f1e2d3c4b5a6978', billing='platform', charge=2)
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'items.0.turn_id'), refused.text)

    def _tool_row(self, kind, tool, conversation_id, agent='core', **values):
        return {**message(kind, conversation_id), 'tool_name': tool, 'agent': agent, **values}

    def test_only_the_help_runs_own_tool_rows_are_audited_in_read_only(self):
        self._suspend_for_non_payment()
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.granted |= {READ_CAP, WRITE_CAP}
        help_tool = HELP_TOOLS[0]['name']
        self.assertEqual(self.api('POST', '/api/v1/ai/audit', message('help', 'r_read_only_help')).status_code, 200)
        audited = self.api('POST', '/api/v1/ai/audit', self._tool_row('read', help_tool, 'r_read_only_help', agent=HELP_AGENT['key']))
        self.assertEqual(audited.status_code, 200, audited.text)
        for row in (
            # The help tool in a conversation the caller never started as help (no run is going there).
            self._tool_row('read', help_tool, 'r_never_started', agent=HELP_AGENT['key']),
            # A tool the help run does not have, even in the help conversation.
            self._tool_row('read', 'probe.list_things', 'r_read_only_help'),
            # A successful write with no run behind it.
            self._tool_row('write_light', 'probe.rename_thing', 'r_paid_before', http_status=200),
        ):
            with self.subTest(tool=row['tool_name'], conversation=row['conversation_id']):
                refused = self.api('POST', '/api/v1/ai/audit', row)
                self.assertEqual((refused.status_code, refused.json()['code']), (403, 'tenant_read_only'), refused.text)
        self.assertEqual(self.env['liwan.ai.audit'].search([('kind', 'not in', ('help',))]).mapped('tool_name'), [help_tool])

    def test_the_read_only_refusal_comes_before_the_tool_permission(self):
        # A caller without the tool's capability learns the tenant's state first, as for every other write of a read-only tenant.
        self._suspend_for_non_payment()
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('POST', '/api/v1/ai/audit', message('help', 'r_read_only_help')).status_code, 200)
        refused = self.api('POST', '/api/v1/ai/audit', self._tool_row('read', 'probe.list_things', 'r_read_only_help'))
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'tenant_read_only'), refused.text)

    def test_a_signature_is_refused_in_read_only(self):
        # The read-only allowance of the acknowledgement covers its revocation only: signing is a tenant write.
        self._suspend_for_non_payment()
        with self.assertRaises(LiwanAccessRule):
            self.env['liwan.ai.consent'].create({
                'user_id': self.manager.id, 'signed_at': fields.Datetime.now(),
                'text_version': SIGNATURE['text_version'], 'text_hash': SIGNATURE['text_hash'],
            })
        self.assertFalse(self.env['liwan.ai.consent'].search([]))

    def test_a_signature_route_is_refused_in_a_read_only_tenant(self):
        self._suspend_for_non_payment()
        self._as_manager()
        refused = self.api('POST', '/api/v1/ai/consent', SIGNATURE)
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'tenant_read_only'), refused.text)
        self.assertFalse(self.env['liwan.ai.consent'].search([]))

    def test_a_withdrawn_consent_is_not_revived_by_a_write(self):
        # The read-only allowance of the acknowledgement is its one-way revocation: no write clears or restamps it.
        self._as_manager()
        self.assertEqual(self.api('POST', '/api/v1/ai/consent', SIGNATURE).status_code, 200)
        consent = self.env['liwan.ai.consent']._liwan_valid_all().with_user(self.manager)
        self._suspend_for_non_payment()
        with self.assertRaises(UserError):
            consent.write({'revoked_by_id': self.manager.id})
        consent.write({'revoked_at': fields.Datetime.now(), 'revoked_by_id': self.manager.id})
        for vals in ({'revoked_at': False}, {'revoked_at': False, 'revoked_by_id': False}, {'revoked_at': fields.Datetime.now()}):
            with self.subTest(vals=vals), self.assertRaises(UserError):
                consent.write(vals)
        self.assertFalse(self.env['liwan.ai.consent']._liwan_valid_all())

    def test_company_notes_are_read_but_not_changed_in_read_only(self):
        self._as_manager()
        self._suspend_for_non_payment()
        read = self.api('GET', '/api/v1/ai/company-memory/authorize')
        self.assertEqual((read.status_code, read.json()), (200, {'company_id': self.env.company.id}), read.text)
        refused = self.api('POST', '/api/v1/ai/company-memory/authorize')
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'tenant_read_only'))

    def test_withdrawing_the_consent_clears_the_index_in_read_only(self):
        # A deployment whose AI service created the queue: the withdrawal must still drop the cursors and the queued
        # events, so no text stays queued for a provider.
        create_knowledge_queue(self.env.cr)
        self.env['liwan.ai.knowledge.cursor'].create({
            'model': 'probe.thing', 'source_company_id': self.env.company.id, 'last_id': 3,
        })
        self.env['liwan.ai.knowledge.pending'].create([
            {'model': 'probe.thing', 'res_id': 7, 'source_company_id': self.env.company.id},
            # The index is the tenant's, not one branch's: a second company's queued row leaves with the same withdrawal.
            {'model': 'probe.thing', 'res_id': 8, 'source_company_id': self.env['res.company'].create({'name': 'Second'}).id},
        ])
        self._as_manager()
        self.assertEqual(self.api('POST', '/api/v1/ai/consent', SIGNATURE).status_code, 200)
        self.env.cr.execute('DELETE FROM liwan_ai.ai_knowledge_queue')
        self._suspend_for_non_payment()
        revoked = self.api('POST', '/api/v1/ai/consent/revoke')
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertFalse(self.env['liwan.ai.knowledge.cursor'].search([]))
        self.assertFalse(self.env['liwan.ai.knowledge.pending'].search([]))
        self.env.cr.execute('SELECT kind FROM liwan_ai.ai_knowledge_queue')
        self.assertEqual([row[0] for row in self.env.cr.fetchall()], ['reset'])

    def test_a_business_write_stays_refused_in_read_only(self):
        self._as_manager()
        self._suspend_for_non_payment()
        settings = self.api('PATCH', '/api/v1/ai/settings', {'provider_mode': 'tenant_key', 'revision': 1})
        self.assertEqual((settings.status_code, settings.json()['code']), (403, 'tenant_read_only'))


@tagged('post_install', '-at_install', 'liwan')
class TestAiReadOnlySeatAndBranch(AiProbe, LiwanApiCase):
    """An active tenant: a read-only seat, or a read-only branch as the caller's company, starts and resumes no paid or setup
    run either. The free help run is the one they keep, as a read-only tenant does, and each refusal names its own state."""

    def setUp(self):
        super().setUp()
        self._install_probe(tools=(*PROBE_TOOLS, *HELP_TOOLS), agents=(PROBE_AGENT, HELP_AGENT))
        self._grant_ai_use(self.employee)
        self.granted |= {READ_CAP, WRITE_CAP}
        self.service = self.env['liwan.entitlement.service'].sudo()

    def _assert_only_the_help_run(self, code):
        self.authenticate('api_emp', 'api_emp_pass_123')
        # The run policy names the state, so apps/web refuses a resume the same way (`assertRunnable`).
        self.assertEqual(self.api('GET', '/api/v1/ai/tools').json()['limits']['policy']['read_only'], code)
        for kind in ('message', 'setup'):
            with self.subTest(kind=kind):
                refused = self.api('POST', '/api/v1/ai/audit', message(kind, f'r_{kind}_{code}'))
                self.assertEqual((refused.status_code, refused.json()['code']), (403, code), refused.text)
        self.assertFalse(self.env['liwan.ai.audit'].search([]))
        # The ORM refuses the same row, whatever route writes it.
        with self.assertRaises(LiwanAccessRule) as caught:
            self.env['liwan.ai.audit'].with_user(self.employee).create(message('message', f'r_orm_{code}'))
        self.assertEqual(caught.exception.code, code)
        help_tool = HELP_TOOLS[0]['name']
        self.assertEqual(self.api('POST', '/api/v1/ai/audit', message('help', 'r_help')).status_code, 200)
        tool_row = {**message('read', 'r_help'), 'tool_name': help_tool, 'agent': HELP_AGENT['key']}
        audited = self.api('POST', '/api/v1/ai/audit', tool_row)
        self.assertEqual(audited.status_code, 200, audited.text)
        for row in (
            # A tool the help run does not have, even in the help conversation.
            {**message('read', 'r_help'), 'tool_name': 'probe.list_things', 'agent': 'core'},
            # A write of a paid run started before the seat or the branch became read-only.
            {**message('write_light', 'r_paid_before'), 'tool_name': 'probe.rename_thing', 'agent': 'core', 'http_status': 200},
        ):
            with self.subTest(tool=row['tool_name']):
                refused = self.api('POST', '/api/v1/ai/audit', row)
                self.assertEqual((refused.status_code, refused.json()['code']), (403, code), refused.text)
        self.assertEqual(self.env['liwan.ai.audit'].search([], order='id').mapped('kind'), ['help', 'read'])

    def test_a_read_only_seat_starts_no_paid_or_setup_run(self):
        self.service._liwan_apply_flags(self.employee, {'liwan_read_only': True})
        self._assert_only_the_help_run('user_read_only')

    def test_a_read_only_branch_starts_no_paid_or_setup_run(self):
        binding = self.env['liwan.tenant.branch'].sudo().create({
            'branch_uid': 'ai-read-only-branch', 'company_id': self.employee.company_id.id, 'operation_id': 'fixture',
        })
        self.service._liwan_apply_flags(binding, {'read_only': True})
        self.assertTrue(self.employee.company_id.liwan_read_only)
        self._assert_only_the_help_run('branch_read_only')

    def _manager_on_a_read_only_seat(self):
        manager = new_test_user(
            self.env, login='ai_seat_admin', password='ai_seat_admin_pass_123', name='Huda',
            groups='liwan_core.group_employee,liwan_ai.group_cap_ai_use',
        )
        self._grant_ai_settings(manager)
        self.service._liwan_apply_flags(manager, {'liwan_read_only': True})
        return manager

    def _sign(self):
        return self.env['liwan.ai.consent'].create({
            'user_id': self.employee.id, 'signed_at': fields.Datetime.now(),
            'text_version': SIGNATURE['text_version'], 'text_hash': SIGNATURE['text_hash'],
        })

    def test_a_read_only_seat_does_not_sign_the_ai_consent(self):
        # Signing switches the assistant on for the whole tenant: a write, refused from a seat that may only read.
        manager = self._manager_on_a_read_only_seat()
        self.authenticate('ai_seat_admin', 'ai_seat_admin_pass_123')
        refused = self.api('POST', '/api/v1/ai/consent', SIGNATURE)
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'user_read_only'), refused.text)
        with self.assertRaises(LiwanAccessRule) as caught:
            self.env['liwan.ai.consent'].with_user(manager).create({
                'user_id': manager.id, 'signed_at': fields.Datetime.now(),
                'text_version': SIGNATURE['text_version'], 'text_hash': SIGNATURE['text_hash'],
            })
        self.assertEqual(caught.exception.code, 'user_read_only')
        self.assertFalse(self.env['liwan.ai.consent'].search([]))

    def test_a_read_only_seat_withdraws_the_ai_consent_and_the_index_is_reset(self):
        create_knowledge_queue(self.env.cr)
        self.env['liwan.ai.knowledge.cursor'].create({'model': 'probe.thing', 'source_company_id': self.env.company.id, 'last_id': 3})
        self.env['liwan.ai.knowledge.pending'].create({'model': 'probe.thing', 'res_id': 7, 'source_company_id': self.env.company.id})
        consent = self._sign()
        self.env.cr.execute('DELETE FROM liwan_ai.ai_knowledge_queue')
        manager = self._manager_on_a_read_only_seat()
        self.authenticate('ai_seat_admin', 'ai_seat_admin_pass_123')
        revoked = self.api('POST', '/api/v1/ai/consent/revoke')
        self.assertEqual(revoked.status_code, 200, revoked.text)
        consent.invalidate_recordset()
        self.assertEqual((bool(consent.revoked_at), consent.revoked_by_id), (True, manager))
        self.assertFalse(self.env['liwan.ai.knowledge.cursor'].search([]))
        self.assertFalse(self.env['liwan.ai.knowledge.pending'].search([]))
        self.env.cr.execute('SELECT kind FROM liwan_ai.ai_knowledge_queue')
        self.assertEqual([row[0] for row in self.env.cr.fetchall()], ['reset'])

    def test_the_withdrawal_passes_the_fence_for_its_own_write_only(self):
        # The pass is set around the validated revocation and the reset it causes: the recordset the caller holds never
        # carries it, and nothing else of the seat's writes on these models is let through.
        manager = self._manager_on_a_read_only_seat()
        consent = self._sign().with_user(manager)
        cursor = self.env['liwan.ai.knowledge.cursor'].create({'model': 'probe.thing', 'source_company_id': self.env.company.id, 'last_id': 3})
        self.assertEqual(write_refusal(cursor.with_user(manager), 'unlink'), 'user_read_only')
        consent.write({'revoked_at': fields.Datetime.now(), 'revoked_by_id': manager.id})
        self.assertNotIn(REVOCATION_CONTEXT, consent.env.context)
        self.assertEqual(write_refusal(consent, 'write', vals={'revoked_at': fields.Datetime.now()}), 'user_read_only')
        self.assertEqual(write_refusal(cursor.with_user(manager), 'unlink'), 'user_read_only')

    def test_a_full_seat_in_a_full_branch_starts_a_paid_run(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertIsNone(self.api('GET', '/api/v1/ai/tools').json()['limits']['policy']['read_only'])
        self.assertEqual(self.api('POST', '/api/v1/ai/audit', message('message', 'r_full')).status_code, 200)
