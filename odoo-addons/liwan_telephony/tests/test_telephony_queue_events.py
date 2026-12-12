# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What the machine route does with a queue call and with an agent the phone system put on a break."""
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import LiwanTelephonyEventsCase, agent_envelope

DID = '+966112000000'
NO_TRACEBACK = 'odoo.addons.liwan_api.controllers.common'


class LiwanTelephonyQueueEventsCase(LiwanTelephonyEventsCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.branch = cls.env['res.company'].create({'name': 'Queue events branch', 'parent_id': cls.company.id})
        cls.branch_extension = cls.env['liwan.telephony.extension'].create({
            'number': '3001', 'company_id': cls.branch.id,
        })
        cls.branch_queue = cls.env['liwan.telephony.queue'].create({
            'name': 'Branch queue', 'number': '7900', 'company_id': cls.branch.id,
        })
        cls.branch_line = cls.env['liwan.telephony.line'].create({
            'name': 'Branch trunk', 'kind': 'sip_trunk', 'auth_method': 'credentials',
            'provider_host': 'sip.branch.test', 'company_id': cls.branch.id,
            'number_ids': [(0, 0, {'number': DID, 'destination_type': 'queue', 'queue_id': cls.branch_queue.id})],
        })
        cls.settings = cls.env['liwan.telephony.settings']._liwan_current()

    def call_of(self, linkedid):
        return self.env['liwan.telephony.call'].search([('linkedid', '=', linkedid)])

    def applied(self, payload):
        result = self.post_event(payload)
        self.assertEqual((result.status_code, result.json().get('applied')), (200, True), result.text)
        return result.json()


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyQueueCallEvents(LiwanTelephonyQueueEventsCase):

    def queue_event(self, event_id, linkedid, **call):
        """An event of a caller waiting in the branch queue, naming the dialled number and no extension."""
        return self.make_envelope(event_id, linkedid=linkedid, **{
            'state': 'ringing', 'connected_number': None, 'dialed_exten': DID, 'answered_at': None,
            'queue_id': self.branch_queue.id, **call,
        })

    def ended_event(self, event_id, linkedid, **call):
        return self.queue_event(
            event_id, linkedid, state='ended', ended_at='2026-11-25T09:01:00.000000Z', **call,
        )

    def test_a_queue_call_is_stored_under_the_queues_branch_and_links_the_agent_who_answers(self):
        self.applied(self.queue_event('q-1', '1764060000.1', line_id=self.branch_line.id))
        call = self.call_of('1764060000.1')
        self.assertEqual(
            (call.company_id, call.queue_id, call.line_id), (self.branch, self.branch_queue, self.branch_line),
        )
        self.assertFalse(call.extension_id)
        self.applied(self.queue_event(
            'q-2', '1764060000.1', state='answered', connected_number='3001', dialed_exten='3001',
            answered_at='2026-11-25T09:00:12.000000Z', queue_outcome='answered',
        ))
        self.assertEqual(call.extension_id, self.branch_extension)
        self.applied(self.ended_event(
            'q-3', '1764060000.1', connected_number='3001', dialed_exten='3001', wait_seconds=12,
            queue_outcome='answered',
        ))
        self.assertEqual(
            (call.state, call.wait_seconds, call.abandoned, call.line_id),
            ('ended', 12, False, self.branch_line),
        )

    def test_an_internal_dial_of_a_branch_queue_is_stored_under_the_branch_from_its_first_event(self):
        self.applied(self.queue_event(
            'q-int-1', '1764060002.1', direction='internal', caller_number='3001', dialed_exten='7900', queue_id=None,
        ))
        call = self.call_of('1764060002.1')
        self.assertEqual((call.company_id, call.direction), (self.branch, 'internal'))
        self.applied(self.queue_event(
            'q-int-2', '1764060002.1', state='answered', connected_number='3001', dialed_exten='3001',
            queue_outcome='answered',
        ))
        self.assertEqual((call.queue_id, call.extension_id), (self.branch_queue, self.branch_extension))

    def test_a_gateway_call_to_a_branch_number_is_stored_under_the_branch_from_its_first_event(self):
        """A gateway's first event comes before the phone system chose the line, and may drop the number's plus."""
        for linkedid, dialled in (('1764060002.2', DID), ('1764060002.3', DID.removeprefix('+'))):
            self.applied(self.queue_event(f'q-did-{linkedid}', linkedid, dialed_exten=dialled, queue_id=None))
            self.assertEqual(self.call_of(linkedid).company_id, self.branch, dialled)
        self.applied(self.ended_event(
            'q-did-end', '1764060002.2', line_id=self.branch_line.id, wait_seconds=12, queue_outcome='abandoned',
        ))
        call = self.call_of('1764060002.2')
        self.assertEqual(
            (call.queue_id, call.line_id, call.abandoned), (self.branch_queue, self.branch_line, True),
        )

    def test_a_dialled_number_places_no_outgoing_call_and_none_two_companies_hold(self):
        self.applied(self.make_envelope(
            'q-out', linkedid='1764060002.4', direction='out', caller_number='1001', connected_number=None,
            dialed_exten=DID,
        ))
        self.assertEqual(self.call_of('1764060002.4').company_id, self.company)
        self.line.write({'number_ids': [(0, 0, {'number': DID})]})
        self.applied(self.queue_event('q-two', '1764060002.5', queue_id=None))
        self.assertEqual(self.call_of('1764060002.5').company_id, self.company)

    def test_a_line_alone_places_a_call_in_its_company(self):
        self.applied(self.make_envelope(
            'q-line', linkedid='1764060000.2', dialed_exten=DID, line_id=self.branch_line.id,
        ))
        call = self.call_of('1764060000.2')
        self.assertEqual((call.company_id, call.line_id), (self.branch, self.branch_line))

    def test_an_archived_queue_still_places_and_names_its_call(self):
        self.branch_queue.active = False
        self.applied(self.queue_event('q-archived', '1764060000.3'))
        call = self.call_of('1764060000.3')
        self.assertEqual((call.company_id, call.queue_id), (self.branch, self.branch_queue))

    def test_a_caller_who_left_is_abandoned_from_the_threshold_on(self):
        self.assertEqual(self.settings.abandoned_threshold_seconds, 5)
        for linkedid, wait, outcome, abandoned in (
            ('1764060000.4', 4, 'abandoned', False),
            ('1764060000.5', 5, 'abandoned', True),
            ('1764060000.6', 60, 'timeout', False),
            ('1764060000.7', 60, 'overflow', False),
        ):
            self.applied(self.ended_event(f'a-{linkedid}', linkedid, wait_seconds=wait, queue_outcome=outcome))
            call = self.call_of(linkedid)
            self.assertEqual((call.wait_seconds, call.abandoned), (wait, abandoned), linkedid)

    def test_abandonment_is_decided_once_by_the_event_that_finishes_the_call(self):
        self.applied(self.queue_event('d-1', '1764060000.8', wait_seconds=30, queue_outcome='abandoned'))
        self.assertFalse(self.call_of('1764060000.8').abandoned)
        self.applied(self.ended_event('d-2', '1764060000.8', wait_seconds=4, queue_outcome='abandoned'))
        self.applied(self.ended_event('d-3', '1764060001.0', wait_seconds=8, queue_outcome='abandoned'))
        self.settings.abandoned_threshold_seconds = 0
        self.applied(self.ended_event('d-4', '1764060000.8', wait_seconds=4, queue_outcome='abandoned'))
        self.settings.abandoned_threshold_seconds = 60
        self.applied(self.ended_event('d-5', '1764060001.0', wait_seconds=8, queue_outcome='abandoned'))
        self.assertFalse(self.call_of('1764060000.8').abandoned)
        self.assertTrue(self.call_of('1764060001.0').abandoned)

    def test_confirmed_callback_after_terminal_corrects_abandonment_and_survives_cdr(self):
        linkedid = '1764060900.1'
        self.applied(self.ended_event('cb-end', linkedid, wait_seconds=45, queue_outcome='abandoned'))
        call = self.call_of(linkedid)
        self.assertTrue(call.abandoned)
        self.applied(self.ended_event('cb-confirmed', linkedid, wait_seconds=45, queue_outcome='callback_requested'))
        self.assertFalse(call.abandoned)
        self.assertEqual(call.queue_outcome, 'callback_requested')
        cdr = self.ended_event('cb-cdr', linkedid, wait_seconds=45, queue_outcome='abandoned')
        cdr.update(source='cdr', reconciled=True)
        self.applied(cdr)
        self.assertFalse(call.abandoned)
        self.assertEqual(call.queue_outcome, 'callback_requested')

    def test_reconciled_callback_is_not_abandoned_and_never_means_human_answered(self):
        payload = self.ended_event('cb-reconciled', '1764060900.2', wait_seconds=60, queue_outcome='callback_requested')
        payload.update(source='cdr', reconciled=True)
        self.applied(payload)
        call = self.call_of('1764060900.2')
        self.assertEqual(call.queue_outcome, 'callback_requested')
        self.assertFalse(call.abandoned or call.answered_at or call.extension_id)

    def test_ids_the_tenant_or_the_calls_company_does_not_hold_are_ignored(self):
        self.applied(self.ended_event(
            'x-1', '1764060000.9', queue_id=999999999, line_id=999999999, wait_seconds=30, queue_outcome='abandoned',
        ))
        unknown = self.call_of('1764060000.9')
        self.assertEqual((unknown.company_id, unknown.abandoned), (self.company, False))
        self.assertFalse(unknown.queue_id or unknown.line_id or unknown.wait_seconds)
        # The call of the main company never takes the branch's queue or line.
        self.applied(self.ended_event(
            'x-2', '1764049999.1', line_id=self.branch_line.id, wait_seconds=30, queue_outcome='abandoned',
        ))
        self.assertEqual(self.call.company_id, self.company)
        self.assertFalse(self.call.queue_id or self.call.line_id or self.call.abandoned)
        # The queue places a call before the line does, and a line of another company is not linked to it.
        self.applied(self.queue_event('x-3', '1764060001.1', line_id=self.line.id))
        placed = self.call_of('1764060001.1')
        self.assertEqual((placed.company_id, placed.queue_id), (self.branch, self.branch_queue))
        self.assertFalse(placed.line_id)

    def test_the_events_identity_only_reads_what_places_a_call(self):
        for model in (
            'liwan.telephony.line', 'liwan.telephony.line.number', 'liwan.telephony.queue', 'liwan.telephony.settings',
        ):
            acting = self.env[model].with_user(self.events_user)
            acting.check_access('read')
            for operation in ('write', 'create', 'unlink'):
                with self.assertRaises(AccessError):
                    acting.check_access(operation)


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyAgentEvents(LiwanTelephonyQueueEventsCase):

    def agent_event(self, event_id, **values):
        return agent_envelope(event_id, database=self.env.cr.dbname, **values)

    def receipts(self, event_id):
        return self.env['liwan.telephony.event'].search([('event_id', '=', event_id)])

    def test_an_agent_event_puts_the_agent_on_a_break_once(self):
        self.extension.write({'agent_status': 'available', 'agent_status_changed_at': '2026-11-25 08:00:00'})
        event = self.agent_event('ag-1')
        first = self.post_event(event)
        self.assertEqual((first.status_code, first.json()), (200, {'applied': True}), first.text)
        self.assertEqual(
            (self.extension.agent_status, self.extension.agent_auto_reason,
             str(self.extension.agent_status_changed_at)),
            ('break', 'missed_calls', '2026-11-25 09:00:05'),
        )
        receipt = self.receipts('ag-1')
        self.assertEqual((len(receipt), receipt.company_id), (1, self.company))
        self.assertFalse(receipt.linkedid or receipt.call_id)
        # The agent comes back, and the retried event does not take them off again.
        self.extension.write({'agent_status': 'available', 'agent_auto_reason': False})
        replay = self.post_event(event)
        self.assertEqual(replay.json(), {'applied': False, 'reason': 'already applied'})
        self.assertEqual(self.extension.agent_status, 'available')
        self.assertEqual(len(self.receipts('ag-1')), 1)

    def test_an_agent_event_older_than_the_current_status_changes_nothing(self):
        self.extension.write({'agent_status': 'available', 'agent_status_changed_at': '2026-11-25 10:00:00'})
        late = self.post_event(self.agent_event('ag-2'))
        self.assertEqual((late.status_code, late.json()), (200, {'applied': False, 'reason': 'superseded'}))
        self.assertEqual(self.extension.agent_status, 'available')

    def test_an_agent_event_reaches_a_branch_extension_and_ignores_an_unknown_one(self):
        self.assertEqual(self.post_event(self.agent_event('ag-3', extension='3001')).json(), {'applied': True})
        self.assertEqual(self.branch_extension.agent_status, 'break')
        self.assertEqual(self.receipts('ag-3').company_id, self.branch)
        unknown = self.post_event(self.agent_event('ag-4', extension='9999'))
        self.assertEqual((unknown.status_code, unknown.json()), (200, {'applied': False, 'reason': 'unknown extension'}))
        self.assertFalse(self.receipts('ag-4'))

    def test_a_malformed_agent_event_answers_422_and_changes_nothing(self):
        base = self.agent_event('ag-5')
        call = self.make_envelope('ag-5')['call']
        with self.assertNoLogs(NO_TRACEBACK, 'ERROR'):
            for payload in (
                {**base, 'call': call},
                {key: value for key, value in base.items() if key != 'agent'},
                {**base, 'agent': None},
                {**base, 'agent': {**base['agent'], 'extension': 'abc'}},
                {**base, 'agent': {**base['agent'], 'extension': 1001}},
                {**base, 'agent': {**base['agent'], 'status': 'available'}},
                {**base, 'agent': {**base['agent'], 'auto_reason': ['missed_calls']}},
                {**base, 'agent': {**base['agent'], 'changed_at': None}},
            ):
                result = self.post_event(payload)
                self.assertEqual((result.status_code, result.json()['code']), (422, 'invalid'), payload)
            wrong_db = self.post_event({**base, 'database': 'other_tenant_db'})
            self.assertEqual(wrong_db.status_code, 403, wrong_db.text)
        self.assertEqual(self.extension.agent_status, 'offline')
        self.assertFalse(self.receipts('ag-5'))
