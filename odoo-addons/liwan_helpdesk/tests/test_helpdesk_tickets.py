# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The ticket routes: create, read, list, assign, move, close, reopen, answer, attach."""
from odoo.fields import Command
from odoo.tests import new_test_user

from .common import (
    FEATURE,
    LiwanHelpdeskCase,
    authenticate_user,
    company_values,
    seed_team,
    set_feature,
)
from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_helpdesk.hooks import ENGINE_STAGES


class TicketApiTest(LiwanHelpdeskCase):

    def setUp(self):
        super().setUp()
        self.customer = self.env['res.partner'].create({
            'name': 'Acme customer', 'liwan_party': True, 'email': 'acme@example.test',
        })

    def test_an_agent_opens_a_ticket_for_a_customer(self):
        self.as_user(self.agent)
        body = self.ticket_body(customer_id=self.customer.id, priority='high')
        self.assertEqual(body['subject'], 'Printer is down')
        self.assertEqual(body['priority'], 'high')
        self.assertEqual(body['requester'], {'kind': 'customer', 'id': self.customer.id, 'name': 'Acme customer'})
        self.assertEqual(body['stage']['closed'], False)
        self.assertEqual(body['assignee']['id'], self.agent.id)
        self.assertTrue(body['number'].startswith(self.settings.reference_prefix))

    def test_the_list_shows_the_ticket_and_its_filters(self):
        self.as_user(self.agent)
        created = self.ticket_body(customer_id=self.customer.id)
        response = self.api('GET', '/api/v1/helpdesk/tickets')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body['total'], 1)
        self.assertEqual(body['items'][0]['id'], created['id'])
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/tickets?state=closed').json()['total'], 0)
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/tickets?assignee=me').json()['total'], 1)
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/tickets?assignee=none').json()['total'], 0)
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/tickets?priority=high').json()['total'], 0)
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/tickets?q=printer').json()['total'], 1)
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/tickets?state=wrong').status_code, 422)

    def test_the_supervisor_assigns_and_releases_the_ticket(self):
        self.as_user(self.agent)
        ticket = self.ticket_body(customer_id=self.customer.id)
        # An agent answers; dispatching needs its own capability.
        denied = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/assign',
                          json={'assignee_id': self.agent2.id})
        self.assertEqual((denied.status_code, denied.json()['code']), (403, 'forbidden'))
        self.as_user(self.supervisor)
        response = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/assign',
                            json={'assignee_id': self.agent2.id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['assignee']['id'], self.agent2.id)
        released = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/assign', json={'assignee_id': None})
        self.assertEqual(released.status_code, 200, released.text)
        self.assertIsNone(released.json()['assignee'])

    def test_the_stage_moves_and_the_ticket_closes_and_reopens(self):
        self.as_user(self.agent)
        ticket = self.ticket_body(customer_id=self.customer.id)
        stages = self.env['helpdesk.ticket.stage'].search([('team_ids', 'in', self.team.ids)], order='sequence')
        progress = stages.filtered(lambda stage: not stage.closed)[1]
        moved = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/stage', json={'stage_id': progress.id})
        self.assertEqual((moved.status_code, moved.json()['stage']['id']), (200, progress.id))
        # Closing is its own capability.
        denied = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/close', json={})
        self.assertEqual((denied.status_code, denied.json()['code']), (403, 'forbidden'))
        closed = self.as_user(self.supervisor).api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/close', json={})
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertTrue(closed.json()['stage']['closed'])
        self.assertTrue(closed.json()['closed_at'])
        again = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/close', json={})
        self.assertEqual((again.status_code, again.json()['code']), (409, 'conflict'))
        reopened = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/reopen', json={})
        self.assertEqual(reopened.status_code, 200, reopened.text)
        self.assertFalse(reopened.json()['stage']['closed'])

    def test_the_thread_keeps_replies_and_internal_notes(self):
        self.as_user(self.agent)
        ticket = self.ticket_body(customer_id=self.customer.id)
        reply = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/messages',
                         json={'body': 'We are on it.'})
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(reply.json()['items'][-1]['body'], '<p>We are on it.</p>')
        self.assertFalse(reply.json()['items'][-1]['internal'])
        note = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/messages',
                        json={'body': 'Spare part ordered.', 'internal': True})
        self.assertTrue(note.json()['items'][-1]['internal'])
        detail = self.api('GET', f'/api/v1/helpdesk/tickets/{ticket["id"]}').json()
        self.assertTrue(detail['first_response']['at'])
        messages = self.api('GET', f'/api/v1/helpdesk/tickets/{ticket["id"]}/messages').json()
        self.assertEqual(messages['total'], 2)

    def test_a_requester_reads_the_public_replies_and_never_an_internal_note(self):
        """The desk's internal notes are its own words: a requester reads the public replies only."""
        self.as_user(self.requester)
        ticket = self.ticket_body(subject='Laptop battery', description='It drains in an hour.')
        self.as_user(self.agent)
        self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/messages', json={'body': 'We are on it.'})
        self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/messages',
                 json={'body': 'Spare part ordered.', 'internal': True})
        # The agent keeps the whole thread and the note stays in it.
        whole = self.api('GET', f'/api/v1/helpdesk/tickets/{ticket["id"]}/messages').json()
        self.assertEqual(whole['total'], 2)
        self.assertTrue(any(message['internal'] for message in whole['items']))
        self.as_user(self.requester)
        seen = self.api('GET', f'/api/v1/helpdesk/tickets/{ticket["id"]}/messages').json()
        self.assertEqual(seen['total'], 1)
        self.assertEqual([message['body'] for message in seen['items']], ['<p>We are on it.</p>'])
        self.assertFalse(any(message['internal'] for message in seen['items']))
        # The requester's own answer answers the public thread only, never the whole one.
        answered = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/messages', json={'body': 'Thanks'})
        self.assertEqual([message['body'] for message in answered.json()['items']],
                         ['<p>We are on it.</p>', '<p>Thanks</p>'])

    def test_a_requester_never_sees_or_downloads_an_internal_note_attachment(self):
        """Odoo links a note's files to the ticket: the requester's lists and downloads must still leave them out."""
        self.as_user(self.requester)
        ticket = self.ticket_body(subject='Laptop battery', description='It drains in an hour.')
        record = self.env['helpdesk.ticket'].browse(ticket['id'])
        reply = record.with_user(self.agent).message_post(
            body='See the guide.', message_type='comment', subtype_xmlid='mail.mt_comment',
            author_id=self.agent.partner_id.id, attachments=[('guide.txt', b'public guide')],
        )
        note = record.with_user(self.agent).message_post(
            body='Cost sheet.', message_type='comment', subtype_xmlid='mail.mt_note',
            author_id=self.agent.partner_id.id, attachments=[('cost.txt', b'internal cost')],
        )
        flagged = record.with_user(self.agent).message_post(
            body='Flagged.', message_type='comment', subtype_xmlid='mail.mt_comment',
            author_id=self.agent.partner_id.id, attachments=[('flagged.txt', b'employee only')],
        )
        flagged.is_internal = True
        public = reply.attachment_ids
        hidden = note.attachment_ids | flagged.attachment_ids
        self.assertEqual(len(hidden), 2)
        base = f'/api/v1/helpdesk/tickets/{ticket["id"]}'

        self.as_user(self.requester)
        names = [item['name'] for item in self.api('GET', base).json()['attachments']]
        self.assertEqual(names, ['guide.txt'])
        listed = self.api('GET', f'{base}/attachments')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual([(item['name'], listed.json()['total']) for item in listed.json()['items']], [('guide.txt', 1)])
        self.assertEqual(self.url_open(f'{base}/attachments/{public.id}/download').status_code, 200)
        for attachment in hidden:
            self.assertEqual(self.url_open(f'{base}/attachments/{attachment.id}/download').status_code, 404)
        self.assertEqual(self.api('POST', f'{base}/messages', json={'body': 'Thanks'}).status_code, 200)
        self.assertEqual([item['name'] for item in self.api('GET', base).json()['attachments']], ['guide.txt'])

        self.as_user(self.agent)
        self.assertEqual(
            sorted(item['name'] for item in self.api('GET', f'{base}/attachments').json()['items']),
            ['cost.txt', 'flagged.txt', 'guide.txt'],
        )
        for attachment in hidden:
            self.assertEqual(self.url_open(f'{base}/attachments/{attachment.id}/download').status_code, 200)

    def test_an_employee_only_comment_is_hidden_from_the_requester_and_shown_to_staff(self):
        """Odoo's employee-only flag hides a message whatever its subtype says."""
        self.as_user(self.requester)
        ticket = self.ticket_body(subject='Laptop battery', description='It drains in an hour.')
        record = self.env['helpdesk.ticket'].browse(ticket['id'])
        for body, flagged in (('Public answer.', False), ('Flagged answer.', True)):
            message = record.with_user(self.agent).message_post(
                body=body, message_type='comment', subtype_xmlid='mail.mt_comment',
                author_id=self.agent.partner_id.id,
            )
            message.is_internal = flagged
        url = f'/api/v1/helpdesk/tickets/{ticket["id"]}/messages'
        self.as_user(self.requester)
        seen = self.api('GET', url).json()
        self.assertEqual([item['body'] for item in seen['items']], ['<p>Public answer.</p>'])
        self.as_user(self.agent)
        whole = self.api('GET', url).json()
        self.assertEqual([(item['body'], item['internal']) for item in whole['items']],
                         [('<p>Public answer.</p>', False), ('<p>Flagged answer.</p>', True)])

    def test_a_comment_without_a_subtype_is_internal_for_the_requester_and_for_the_badge(self):
        """One rule decides both: what the requester's thread leaves out is what the desk reads as internal."""
        self.as_user(self.requester)
        ticket = self.ticket_body(subject='Laptop battery', description='It drains in an hour.')
        record = self.env['helpdesk.ticket'].browse(ticket['id'])
        for body, has_subtype in (('Public answer.', True), ('Untyped answer.', False)):
            message = record.with_user(self.agent).message_post(
                body=body, message_type='comment', subtype_xmlid='mail.mt_comment',
                author_id=self.agent.partner_id.id,
            )
            if not has_subtype:
                message.subtype_id = False
        url = f'/api/v1/helpdesk/tickets/{ticket["id"]}/messages'
        self.as_user(self.requester)
        seen = self.api('GET', url).json()
        self.assertEqual([(item['body'], item['internal']) for item in seen['items']],
                         [('<p>Public answer.</p>', False)])
        self.as_user(self.agent)
        whole = self.api('GET', url).json()
        self.assertEqual([(item['body'], item['internal']) for item in whole['items']],
                         [('<p>Public answer.</p>', False), ('<p>Untyped answer.</p>', True)])

    def test_an_employee_opens_and_follows_their_own_request(self):
        self.as_user(self.requester)
        body = self.ticket_body(subject='Laptop battery', description='It drains in an hour.')
        self.assertEqual(body['requester'], {'kind': 'employee', 'id': self.requester.id, 'name': 'helpdesk_requester'})
        self.assertIsNone(body['assignee'])
        detail = self.api('GET', f'/api/v1/helpdesk/tickets/{body["id"]}')
        self.assertEqual(detail.status_code, 200, detail.text)
        reply = self.api('POST', f'/api/v1/helpdesk/tickets/{body["id"]}/messages', json={'body': 'Any update?'})
        self.assertEqual(reply.status_code, 200, reply.text)
        # The list is theirs alone, and somebody else's ticket is not found.
        listed = self.api('GET', '/api/v1/helpdesk/tickets').json()
        self.assertEqual([row['id'] for row in listed['items']], [body['id']])
        colleague_ticket = self.env['helpdesk.ticket'].create({
            'name': 'Not yours', 'description': '<p>Not yours</p>', 'company_id': self.company.id,
            'team_id': self.team.id, 'stage_id': self.team._get_applicable_stages()[:1].id,
        })
        other = self.api('GET', f'/api/v1/helpdesk/tickets/{colleague_ticket.id}')
        self.assertEqual((other.status_code, other.json()['code']), (404, 'not_found'))

    def test_the_thread_and_the_type_follow_the_ticket_company(self):
        """The desk role is per company: what a caller reads is decided by the ticket's company.

        A request serves one company, so a ticket of another company stays out of reach whatever role the
        caller holds there; inside the ticket's company the agent reads the notes and the type while a
        requester reads the public replies only.
        """
        self.other_team.write({'user_ids': [(4, self.other_agent.id)]})
        ticket_type = self.env['helpdesk.ticket.type'].create({'name': 'Hardware'})
        elsewhere = self._two_company_member('notes_agent_elsewhere', self.company)
        here = self._two_company_member('notes_agent_here', self.other_company)
        self.other_team.write({'user_ids': [(4, here.id)]})
        tickets = {}
        for login, requester in (('elsewhere', elsewhere), ('here', here)):
            tickets[login] = self.env['helpdesk.ticket'].with_company(self.other_company).create({
                'name': f'Printer of {login}', 'description': '<p>It does not print.</p>',
                'team_id': self.other_team.id, 'company_id': self.other_company.id,
                'type_id': ticket_type.id, 'liwan_requester_user_id': requester.id,
            })
            tickets[login].with_user(self.other_agent).message_post(
                body='<p>Spare part ordered.</p>', message_type='comment',
                subtype_xmlid='mail.mt_note', author_id=self.other_agent.partner_id.id,
            )

        # The main company is active: the other company's ticket is out of reach, though the agent role there
        # belongs to the caller.
        self.as_user(elsewhere)
        self.assertEqual(self.api('GET', f'/api/v1/helpdesk/tickets/{tickets["elsewhere"].id}').status_code, 404)
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/tickets').json()['total'], 0)

        # Inside the ticket's own company the requester reads the public replies and never the note or the type.
        elsewhere.company_id = self.other_company.id
        self.as_user(elsewhere)
        detail = self.api('GET', f'/api/v1/helpdesk/tickets/{tickets["elsewhere"].id}')
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertIsNone(detail.json()['type'])
        answered = self.api('POST', f'/api/v1/helpdesk/tickets/{tickets["elsewhere"].id}/messages',
                            json={'body': 'When is it back?'})
        self.assertEqual(answered.status_code, 200, answered.text)
        for items in (self.api('GET', f'/api/v1/helpdesk/tickets/{tickets["elsewhere"].id}/messages').json()['items'],
                      answered.json()['items']):
            self.assertFalse(any('Spare part ordered' in item['body'] for item in items))

        # The agent of the same company keeps the whole thread and the type, and may write a note.
        here.company_id = self.other_company.id
        self.as_user(here)
        detail = self.api('GET', f'/api/v1/helpdesk/tickets/{tickets["here"].id}')
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()['type']['name'], 'Hardware')
        note = self.api('POST', f'/api/v1/helpdesk/tickets/{tickets["here"].id}/messages',
                        json={'body': 'Warranty checked.', 'internal': True})
        self.assertEqual(note.status_code, 200, note.text)
        self.assertTrue(any('Spare part ordered' in item['body'] for item in note.json()['items']))
        self.assertTrue(any(item['internal'] for item in note.json()['items']))

    def _two_company_member(self, login, agent_company):
        """A member who holds the desk agent role in ``agent_company`` and only asks in the other one."""
        user = new_test_user(
            self.env, login=login, password=f'{login}_pass_123', name=login,
            groups='liwan_core.group_employee', company_id=self.company.id,
        )
        user.company_ids = [(6, 0, [self.company.id, self.other_company.id])]
        asking_company = self.other_company if agent_company == self.company else self.company
        # The service role writer takes one company at a time, so the two grants are written row by row.
        Assignment = self.env['liwan.access.assignment']
        Assignment.create({'user_id': user.id, 'company_id': agent_company.id,
                           'role_id': self.env.ref('liwan_helpdesk.role_helpdesk_agent').id})
        Assignment.create({'user_id': user.id, 'company_id': asking_company.id,
                           'role_id': self.env.ref('liwan_core.role_employee').id})
        return user

    def test_the_request_body_is_validated(self):
        self.as_user(self.agent)
        self.assertEqual(self.api('POST', '/api/v1/helpdesk/tickets', json={'description': 'x'}).json()['field'], 'subject')
        self.assertEqual(self.api('POST', '/api/v1/helpdesk/tickets', json={'subject': 'x'}).json()['field'], 'description')
        self.assertEqual(self.create_ticket(priority='urgent').status_code, 200)
        unknown = self.create_ticket(priority='whenever')
        self.assertEqual((unknown.status_code, unknown.json()['code'], unknown.json()['field']), (422, 'invalid', 'priority'))
        extra = self.create_ticket(wat='x')
        self.assertEqual((extra.status_code, extra.json()['code']), (422, 'invalid'))
        missing_customer = self.create_ticket(customer_id=999999999)
        self.assertEqual((missing_customer.status_code, missing_customer.json()['code']), (404, 'not_found'))
        ticket = self.ticket_body()
        self.assertEqual(self.api('PATCH', f'/api/v1/helpdesk/tickets/{ticket["id"]}',
                                  json={'assignee_id': self.agent2.id}).status_code, 403)

    def test_another_company_ticket_is_not_found(self):
        self.as_user(self.agent)
        foreign = self.env['helpdesk.ticket'].create({
            'name': 'Other tenant ticket', 'description': '<p>Other tenant</p>',
            'company_id': self.other_company.id, 'team_id': self.other_team.id,
            'stage_id': self.other_team._get_applicable_stages()[:1].id,
        })
        response = self.api('GET', f'/api/v1/helpdesk/tickets/{foreign.id}')
        self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'))
        listed = self.api('GET', '/api/v1/helpdesk/tickets').json()
        self.assertEqual(listed['total'], 0)

    def test_a_closed_feature_refuses_every_route(self):
        self.as_user(self.agent)
        set_feature(self, FEATURE, False)
        try:
            response = self.api('GET', '/api/v1/helpdesk/tickets')
            self.assertEqual((response.status_code, response.json()['code']), (403, 'feature_not_included'))
            created = self.create_ticket()
            self.assertEqual(created.status_code, 403)
        finally:
            set_feature(self, FEATURE, True)

    def test_attachments_upload_list_and_download(self):
        self.as_user(self.agent)
        ticket = self.ticket_body(customer_id=self.customer.id)
        uploaded = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/attachments', json={
            'name': 'screen.txt', 'mimetype': 'text/plain', 'data': self.encoded('a screenshot'),
        })
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        attachment = uploaded.json()['items'][0]
        self.assertEqual(attachment['name'], 'screen.txt')
        listed = self.api('GET', f'/api/v1/helpdesk/tickets/{ticket["id"]}/attachments').json()
        self.assertEqual(listed['total'], 1)
        download = self.url_open(f'/api/v1/helpdesk/tickets/{ticket["id"]}/attachments/{attachment["id"]}/download')
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, b'a screenshot')
        removed = self.api('DELETE', f'/api/v1/helpdesk/tickets/{ticket["id"]}/attachments/{attachment["id"]}', json={})
        self.assertEqual(removed.json()['items'], [])

    def test_requester_uploads_only_to_their_own_ticket(self):
        self.as_user(self.requester)
        own = self.ticket_body()
        payload = {'name': 'screen.txt', 'mimetype': 'text/plain', 'data': self.encoded('screen')}
        uploaded = self.api('POST', f'/api/v1/helpdesk/tickets/{own["id"]}/attachments', json=payload)
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        attachment = uploaded.json()['items'][0]
        deleted = self.api('DELETE', f'/api/v1/helpdesk/tickets/{own["id"]}/attachments/{attachment["id"]}', json={})
        self.assertEqual(deleted.status_code, 403)
        # A requester with read visibility through another desk capability must still own the request to upload.
        role = self.env['liwan.access.role'].create({
            'key': 'upload_reader', 'name_ar': 'Upload reader', 'name_en': 'Upload reader', 'type': 'custom',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([('key', 'in', [
                'helpdesk.tickets.read', 'helpdesk.requests.read', 'helpdesk.requests.create',
            ])]).ids)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(self.requester, [{
            'role_id': role.id, 'company_id': self.company.id,
        }])
        self.settings.visibility = 'all'
        self.as_user(self.agent)
        other = self.ticket_body(customer_id=self.customer.id)
        self.as_user(self.requester)
        refused = self.api('POST', f'/api/v1/helpdesk/tickets/{other["id"]}/attachments', json=payload)
        self.assertEqual(refused.status_code, 403, refused.text)

    def test_an_attachment_on_a_closed_ticket_is_refused(self):
        """A closed ticket takes no new file, as it takes no new reply."""
        self.as_user(self.agent)
        ticket = self.ticket_body(customer_id=self.customer.id)
        self.as_user(self.supervisor).api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/close', json={})
        self.as_user(self.agent)
        refused = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/attachments', json={
            'name': 'late.txt', 'mimetype': 'text/plain', 'data': self.encoded('too late'),
        })
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'invalid'))
        self.assertEqual(self.api('GET', f'/api/v1/helpdesk/tickets/{ticket["id"]}/attachments').json()['total'], 0)

    def test_the_summary_counts_what_the_caller_reads(self):
        self.as_user(self.agent)
        self.ticket_body(customer_id=self.customer.id)
        self.env['helpdesk.ticket'].create({
            # The engine's own auto-assign company flag is on by default; a ticket LiwanOS creates
            # always carries its own assignee choice, so the fixture states it too.
            'name': 'Unassigned one', 'description': '<p>Unassigned</p>', 'company_id': self.company.id,
            'team_id': self.team.id, 'stage_id': self.team._get_applicable_stages()[:1].id, 'user_id': False,
        })
        body = self.api('GET', '/api/v1/helpdesk/summary').json()
        self.assertEqual(body['open'], 2)
        self.assertEqual(body['mine'], 1)
        self.assertEqual(body['unassigned'], 1)
        self.assertEqual(body['overdue'], 0)

    def test_ticket_reference_offers_only_applicable_stages(self):
        self.as_user(self.agent)
        ticket = self.ticket_body()
        other_team = self._team(self.company, 'Another support team')
        other_stages = other_team._get_applicable_stages().filtered(lambda stage: stage.team_ids)
        shared = self.env['helpdesk.ticket.stage'].create({
            'name': 'Shared ticket stage', 'company_id': self.company.id,
        })
        response = self.api('GET', f'/api/v1/helpdesk/reference?ticket_id={ticket["id"]}')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        offered = {stage['id'] for stage in body['stages']}
        self.assertIn(shared.id, offered)
        self.assertTrue(set(self.team._get_applicable_stages().ids) <= offered)
        self.assertFalse(set(other_stages.ids) & offered)
        # The edit form still receives every visible team as a valid reassignment target.
        self.assertIn(other_team.id, {team['id'] for team in body['teams']})
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/reference?ticket_id=999999999').status_code, 404)
        foreign = self.env['helpdesk.ticket'].with_company(self.other_company).create({
            'name': 'Foreign', 'description': '<p>Foreign support request.</p>',
            'company_id': self.other_company.id, 'team_id': self.other_team.id,
            'stage_id': self.other_team._get_applicable_stages().filtered(lambda stage: not stage.closed)[:1].id,
        })
        self.assertEqual(self.api('GET', f'/api/v1/helpdesk/reference?ticket_id={foreign.id}').status_code, 404)

    def test_the_reference_lists_serve_the_company(self):
        self.as_user(self.agent)
        body = self.api('GET', '/api/v1/helpdesk/reference').json()
        self.assertIn(self.team.id, [team['id'] for team in body['teams']])
        self.assertTrue(body['stages'])
        self.assertIn('closed', body['stages'][0])

    def test_a_duplicate_is_merged_into_the_target(self):
        self.as_user(self.supervisor)
        target = self.ticket_body(subject='Printer is down')
        source = self.ticket_body(subject='Printer does not print')
        attachment = self.env['ir.attachment'].create({
            'name': 'log.txt', 'raw': b'log', 'res_model': 'helpdesk.ticket', 'res_id': source['id'],
            'type': 'binary', 'mimetype': 'text/plain',
        })
        merged = self.api('POST', f'/api/v1/helpdesk/tickets/{target["id"]}/merge',
                          json={'source_ids': [source['id']]})
        self.assertEqual(merged.status_code, 200, merged.text)
        source_ticket = self.env['helpdesk.ticket'].browse(source['id'])
        self.assertEqual(source_ticket.duplicate_id.id, target['id'])
        self.assertTrue(source_ticket.stage_id.closed)
        self.assertEqual(attachment.res_id, target['id'])
        notes = self.env['mail.message'].search([
            ('model', '=', 'helpdesk.ticket'), ('res_id', '=', target['id']), ('subtype_id.internal', '=', True),
        ])
        self.assertTrue(any('Merged' in (note.body or '') for note in notes))
        # An agent answers but does not merge.
        self.as_user(self.agent)
        denied = self.api('POST', f'/api/v1/helpdesk/tickets/{target["id"]}/merge',
                          json={'source_ids': [source['id']]})
        self.assertEqual((denied.status_code, denied.json()['code']), (403, 'forbidden'))

    def test_a_merge_keeps_an_internal_note_file_away_from_the_target_requester(self):
        """A merge moves the file to the target and leaves its note on the source: the file stays internal."""
        self.as_user(self.requester)
        target = self.ticket_body(subject='Printer is down')
        self.as_user(self.supervisor)
        source = self.ticket_body(subject='Printer does not print')
        source_record = self.env['helpdesk.ticket'].browse(source['id'])
        note = source_record.with_user(self.agent).message_post(
            body='Cost sheet.', message_type='comment', subtype_xmlid='mail.mt_note',
            author_id=self.agent.partner_id.id, attachments=[('cost.txt', b'internal cost')],
        )
        reply = source_record.with_user(self.agent).message_post(
            body='See the guide.', message_type='comment', subtype_xmlid='mail.mt_comment',
            author_id=self.agent.partner_id.id, attachments=[('guide.txt', b'public guide')],
        )
        merged = self.api('POST', f'/api/v1/helpdesk/tickets/{target["id"]}/merge',
                          json={'source_ids': [source['id']]})
        self.assertEqual(merged.status_code, 200, merged.text)
        self.assertEqual(note.attachment_ids.res_id, target['id'])
        base = f'/api/v1/helpdesk/tickets/{target["id"]}'

        self.as_user(self.requester)
        self.assertEqual([item['name'] for item in self.api('GET', f'{base}/attachments').json()['items']], ['guide.txt'])
        self.assertEqual(self.url_open(f'{base}/attachments/{reply.attachment_ids.id}/download').status_code, 200)
        self.assertEqual(self.url_open(f'{base}/attachments/{note.attachment_ids.id}/download').status_code, 404)

        self.as_user(self.agent)
        self.assertEqual(self.api('GET', f'{base}/attachments').json()['total'], 2)

    def test_the_customer_link_travels_to_a_writer_only(self):
        self.as_user(self.agent)
        ticket = self.ticket_body(customer_id=self.customer.id)
        self.env['ir.config_parameter'].sudo().set_param('web.base.url', 'https://tenant.example.test/')
        detail = self.api('GET', f'/api/v1/helpdesk/tickets/{ticket["id"]}').json()
        self.assertTrue(detail['portal_link'].startswith('https://tenant.example.test/support/%s?token=' % ticket['id']))
        # A requester reads their own ticket without the link.
        self.as_user(self.requester)
        own = self.ticket_body(subject='Mine', description='Only mine.')
        seen = self.api('GET', f'/api/v1/helpdesk/tickets/{own["id"]}').json()
        self.assertIsNone(seen['portal_link'])

    def test_the_engine_english_stages_are_archived_and_never_offered(self):
        """The engine's six stages have no company and no team, so they would apply to every team; the hook archives them."""
        for xmlid in ENGINE_STAGES:
            stage = self.env.ref(xmlid)
            self.assertFalse(stage.active, xmlid)
        applicable = self.team._get_applicable_stages()
        self.assertTrue(applicable, 'the seeded stages must stay applicable')
        self.assertFalse(applicable.filtered(lambda stage: not stage.company_id), 'an engine stage still applies')
        self.as_user(self.agent)
        offered = self.api('GET', '/api/v1/helpdesk/reference').json()['stages']
        self.assertFalse({'New', 'Done', 'Cancelled', 'Rejected'} & {stage['name'] for stage in offered})

    def test_an_agent_without_assign_saves_the_form_with_the_same_team_but_cannot_move_it(self):
        """The edit form always sends the team: naming the current one is no move, naming another one is."""
        self.as_user(self.agent)
        ticket = self.ticket_body()
        same = self.api('PATCH', f'/api/v1/helpdesk/tickets/{ticket["id"]}',
                        json={'subject': 'Renamed', 'team_id': self.team.id})
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(same.json()['subject'], 'Renamed')
        other = self.env['helpdesk.ticket.team'].create({'name': 'Other desk', 'company_id': self.company.id})
        moved = self.api('PATCH', f'/api/v1/helpdesk/tickets/{ticket["id"]}', json={'team_id': other.id})
        self.assertEqual((moved.status_code, moved.json()['code']), (403, 'forbidden'))

    def test_only_an_agent_may_list_the_customers_a_ticket_is_opened_for(self):
        """An employee names no customer on a request, so the customer list is not theirs to read either."""
        self.as_user(self.requester)
        self.assertEqual(self.api('GET', '/api/v1/customers/pick').status_code, 403)
        self.as_user(self.agent)
        self.assertEqual(self.api('GET', '/api/v1/customers/pick').status_code, 200)

    def test_every_write_answers_the_detail_shape_the_screen_parses(self):
        """The client's schema is strict: a write that omitted the attachments would land and then report failure."""
        self.as_user(self.agent)
        ticket = self.ticket_body(customer_id=self.customer.id)
        created_keys = {'attachments', 'portal_link', 'related', 'first_response', 'description'}
        self.assertLessEqual(created_keys, set(ticket))
        updated = self.api('PATCH', f'/api/v1/helpdesk/tickets/{ticket["id"]}',
                           json={'subject': 'Printer is down (again)'})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertLessEqual(created_keys, set(updated.json()))
        # Every answering route returns the detail shape: a write that omitted the attachments would land on the
        # server and then fail the client's strict schema, so the screen would report failure for a saved change.
        staged = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/stage',
                          json={'stage_id': self.team._get_applicable_stages()[1].id})
        self.assertEqual(staged.status_code, 200, staged.text)
        self.assertLessEqual(created_keys, set(staged.json()), 'stage')
        # Closing and reopening are the supervisor's right, not the agent's.
        self.as_user(self.supervisor)
        for action in ('close', 'reopen'):
            response = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/{action}', json={})
            self.assertEqual(response.status_code, 200, '%s: %s' % (action, response.text))
            self.assertLessEqual(created_keys, set(response.json()), action)


class BranchTicketScopeTest(LiwanApiCase):
    """A ticket action is authorised in the company that owns the ticket.

    The fixture is a fresh company and one branch of it: creating a company schedules the load of its
    parent's chart template, so a branch of the tenant's charted root fails the class setup. The fresh
    parent carries no chart, and the branch therefore loads none either. The session users are homed in the
    parent, which is the session company of the cases that work there; the branch is reached by switching.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_feature(cls, FEATURE, True)
        cls.root = cls.env['res.company'].create(company_values(cls.env, 'Scope root company'))
        cls.branch = cls.env['res.company'].create(
            company_values(cls.env, 'Scope branch company', parent_id=cls.root.id))
        cls.team = seed_team(cls.env, cls.branch, 'Scope branch support')
        stages = cls.team._get_applicable_stages().sorted('sequence')
        cls.open_stage = stages.filtered(lambda stage: not stage.closed)[:1]
        cls.closed_stage = stages.filtered(lambda stage: stage.closed)[:1]
        assert cls.open_stage and cls.closed_stage, 'the branch team needs an open and a closed stage'
        # A second branch with a waiting stage and no closed one, and no team of its own.
        cls.open_only = cls.env['res.company'].create(
            company_values(cls.env, 'Scope waiting company', parent_id=cls.root.id))
        cls.waiting_stage = cls.env['helpdesk.ticket.stage'].create({
            'name': 'Waiting on customer', 'sequence': 1, 'closed': False, 'unattended': True,
            'company_id': cls.open_only.id,
        })
        agent = 'liwan_helpdesk.role_helpdesk_agent'
        supervisor = 'liwan_helpdesk.role_helpdesk_supervisor'
        both = [cls.root, cls.branch]
        # Supervises the parent company and only answers in the branch: the shape the fix refuses.
        cls.parent_supervisor = cls._member(
            'scope_parent_supervisor', cls.root, both, {cls.root: supervisor, cls.branch: agent})
        cls.supervisor = cls._member(
            'scope_branch_supervisor', cls.root, [cls.root, cls.branch, cls.open_only],
            {cls.branch: supervisor, cls.open_only: supervisor})
        cls.agent = cls._member('scope_branch_agent', cls.root, both, {cls.branch: agent})
        cls.agent2 = cls._member('scope_branch_agent2', cls.root, both, {cls.branch: agent})
        # A branch employee with no membership of the parent: assignment follows the ticket company.
        cls.colleague = cls._member('scope_branch_colleague', cls.branch, [cls.branch], {cls.branch: agent})
        # Supervises the parent and is no member of the branch, so its tickets stay out of reach.
        cls.root_supervisor = cls._member(
            'scope_root_supervisor', cls.root, [cls.root], {cls.root: supervisor})
        cls.team.write({'user_ids': [
            (4, user.id) for user in (cls.parent_supervisor, cls.supervisor, cls.agent, cls.agent2)
        ]})

    @classmethod
    def _member(cls, login, home, companies, roles):
        """A member of ``companies``, homed in ``home``, holding one desk role per company.

        The service role writer takes the home company alone, so the other company's grant is one
        assignment row of its own.
        """
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login,
            groups='liwan_core.group_employee', company_id=home.id,
            company_ids=[Command.set([company.id for company in companies])],
        )
        for company, role in roles.items():
            cls.env['liwan.access.assignment'].create({
                'user_id': user.id, 'company_id': company.id, 'role_id': cls.env.ref(role).id,
            })
        return user

    def sign_in(self, user, company):
        """Sign ``user`` in and make ``company`` the working company the session acts in."""
        authenticate_user(self, user)
        if company == user.company_id:
            return
        switched = self.api('POST', '/api/v1/me/company', json={'company_id': company.id})
        self.assertEqual(switched.status_code, 200, switched.text)

    # --------------------------------------------------------------- the ticket's own company

    def _branch_ticket(self, **values):
        """A ticket of the branch team, as the engine holds it before any route touches it."""
        return self.env['helpdesk.ticket'].with_company(self.branch).create({
            'name': 'Branch printer is down', 'description': '<p>It does not print.</p>',
            'company_id': self.branch.id, 'team_id': self.team.id,
            'stage_id': self.open_stage.id, 'user_id': self.agent.id,
            **values,
        })

    def _waiting_ticket(self):
        """A teamless ticket of the company whose only stage it waits in."""
        return self.env['helpdesk.ticket'].with_company(self.open_only).create({
            'name': 'Waiting printer', 'description': '<p>It does not print.</p>',
            'company_id': self.open_only.id, 'team_id': False,
            'stage_id': self.waiting_stage.id, 'user_id': False,
        })

    def _stored(self, ticket_id):
        """The ticket as the transaction holds it now, past the values loaded before the request."""
        self.env.invalidate_all()
        return self.env['helpdesk.ticket'].browse(ticket_id)

    def _notifications(self, ticket_id):
        """The desk's bell rows about ``ticket_id``: the assign notification the ticket service delivers."""
        return self.env['mail.message'].search([
            ('model', '=', 'helpdesk.ticket'), ('res_id', '=', ticket_id),
            ('liwan_notification_kind', '=', 'helpdesk.assigned'),
        ])

    def test_a_parent_supervisor_without_the_branch_capability_cannot_assign_a_branch_ticket(self):
        """Dispatching is the ticket company's capability: supervising its parent company grants nothing here."""
        ticket = self._branch_ticket()
        before_assignee, before_activity = ticket.user_id, ticket.liwan_last_activity_at
        self.sign_in(self.parent_supervisor, self.root)
        response = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/assign',
                            json={'assignee_id': self.agent2.id})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
        stored = self._stored(ticket.id)
        self.assertEqual(stored.user_id, before_assignee)
        self.assertEqual(stored.liwan_last_activity_at, before_activity)
        self.assertFalse(self._notifications(ticket.id))

    def test_the_same_supervisor_cannot_close_or_reopen_the_branch_ticket(self):
        """Closing and reopening are the branch's own capability, in either direction."""
        tickets = ((self._branch_ticket(), 'close'),
                   (self._branch_ticket(stage_id=self.closed_stage.id), 'reopen'))
        self.sign_in(self.parent_supervisor, self.root)
        for ticket, action in tickets:
            stage_id = ticket.stage_id.id
            response = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/{action}', json={})
            self.assertEqual(response.status_code, 403, '%s: %s' % (action, response.text))
            self.assertEqual(response.json()['code'], 'forbidden', action)
            self.assertEqual(self._stored(ticket.id).stage_id.id, stage_id, action)

    def test_a_stage_move_into_a_closed_stage_is_refused_without_the_branch_capability(self):
        """A closed stage is a closing, so the move needs the branch's close capability and not only a write."""
        ticket = self._branch_ticket()
        self.sign_in(self.parent_supervisor, self.root)
        response = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/stage',
                            json={'stage_id': self.closed_stage.id})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
        self.assertEqual(self._stored(ticket.id).stage_id.id, self.open_stage.id)

    def test_a_branch_supervisor_keeps_its_transitions(self):
        """The capability held in the ticket's own company still assigns, closes and reopens, records and all."""
        ticket = self._branch_ticket()
        self.sign_in(self.supervisor, self.branch)
        assigned = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/assign',
                            json={'assignee_id': self.agent2.id})
        self.assertEqual(assigned.status_code, 200, assigned.text)
        self.assertEqual(assigned.json()['assignee']['id'], self.agent2.id)
        bell = self._notifications(ticket.id)
        self.assertEqual(len(bell), 1)
        self.assertEqual(self.env['mail.notification'].search_count([
            ('mail_message_id', 'in', bell.ids),
            ('res_partner_id', '=', self.agent2.partner_id.id),
            ('notification_type', '=', 'inbox'),
        ]), 1)
        closed = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/close', json={})
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertTrue(closed.json()['stage']['closed'])
        self.assertTrue(closed.json()['closed_at'])
        reopened = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/reopen', json={})
        self.assertEqual(reopened.status_code, 200, reopened.text)
        self.assertFalse(reopened.json()['stage']['closed'])

    def test_a_teamless_branch_ticket_closes_and_reopens_in_the_branch_company(self):
        """A teamless ticket has no team to take its stages from, so its own company owns them.

        The parent company has a desk with a closed stage of its own, so a fallback to the session company would
        write that parent stage into a branch ticket: the transition is allowed, the stage it lands on is not.
        """
        seed_team(self.env, self.root, 'Scope root support')
        branch_stages = self.env['helpdesk.ticket.stage'].search([('company_id', '=', self.branch.id)])
        self.assertTrue(branch_stages.filtered(lambda stage: stage.closed), 'the branch needs a closed stage')
        # No user either: the engine derives a team from the assignee's own teams.
        ticket = self._branch_ticket(team_id=False, user_id=False)
        self.assertFalse(ticket.team_id, 'the case needs a teamless ticket')
        self.sign_in(self.supervisor, self.root)
        for action, closed in (('close', True), ('reopen', False)):
            response = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/{action}', json={})
            self.assertEqual(response.status_code, 200, '%s: %s' % (action, response.text))
            stored = self._stored(ticket.id)
            self.assertIn(stored.stage_id, branch_stages, action)
            self.assertEqual(stored.stage_id.company_id, self.branch, action)
            self.assertEqual(stored.stage_id.closed, closed, action)

    def test_the_customer_page_closes_a_teamless_branch_ticket_in_the_branch_company(self):
        """The page authorises by the ticket's token alone, so the closed stage it writes is the branch's.

        The page admits only a ticket of the tenant, so the fixture's parent company is made the tenant root here: the
        branch it holds is then the shape a customer's desk has. A teamless branch ticket has no team to take a stage
        from, and the page carries no session company of its own to fall back on.
        """
        profile = self.env.ref('liwan_platform.tenant_profile')
        set_feature(self, 'helpdesk.portal', True)
        self.addCleanup(set_feature, self, 'helpdesk.portal', False)
        self.addCleanup(profile.write, {'root_company_id': profile.root_company_id.id})
        profile.root_company_id = self.root
        ticket = self._branch_ticket(team_id=False, user_id=False)
        portal = self.env['liwan.helpdesk.portal']
        portal._liwan_close(ticket.id, portal._liwan_issue_token(ticket))
        stored = self._stored(ticket.id)
        self.assertTrue(stored.stage_id.closed)
        self.assertEqual(stored.stage_id.company_id, self.branch)

    def test_the_auto_close_cron_closes_a_teamless_branch_ticket_in_the_branch_company(self):
        """The run elevates, so only the ticket's own company may name the closed stage it lands on."""
        ticket = self._branch_ticket(team_id=False, user_id=False)
        self.env['liwan.helpdesk.cron']._liwan_close_ticket(ticket)
        stored = self._stored(ticket.id)
        self.assertTrue(stored.stage_id.closed)
        self.assertEqual(stored.stage_id.company_id, self.branch)

    def test_a_company_without_the_stage_a_transition_needs_refuses_the_close_and_the_reopen(self):
        """A transition lands on the stage of the ticket's own company, which may have none of the kind it needs.

        The company owns one waiting stage and no closed one, so the close has nothing to land on; once that stage is
        the closed one the reopen has no open stage. Both answers are the 422 that names the stage, and the stage the
        ticket holds stays as it was.
        """
        ticket = self._waiting_ticket()
        self.sign_in(self.supervisor, self.open_only)
        closed = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/close', json={})
        self.assertEqual((closed.status_code, closed.json()['code']), (422, 'invalid'))
        self.assertEqual(closed.json()['field'], 'stage_id')
        self.assertEqual(self._stored(ticket.id).stage_id, self.waiting_stage)
        # The tenant closes its only stage, so the ticket is closed with no open stage left to reopen into.
        self.waiting_stage.closed = True
        reopened = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/reopen', json={})
        self.assertEqual((reopened.status_code, reopened.json()['code']), (422, 'invalid'))
        self.assertEqual(reopened.json()['field'], 'stage_id')
        self.assertEqual(self._stored(ticket.id).stage_id, self.waiting_stage)

    def test_the_customer_reply_is_recorded_when_the_company_has_no_open_stage(self):
        """The page keeps the ticket where it waits and still records the answer when no open stage is left.

        The company's waiting stage is the only one it has and the desk archived it, so the page's reopen lookup finds
        no open stage: the page suppresses that refusal and the answer lands on the ticket, stage unchanged.
        """
        profile = self.env.ref('liwan_platform.tenant_profile')
        set_feature(self, 'helpdesk.portal', True)
        self.addCleanup(set_feature, self, 'helpdesk.portal', False)
        self.addCleanup(profile.write, {'root_company_id': profile.root_company_id.id})
        profile.root_company_id = self.root
        ticket = self._waiting_ticket()
        self.waiting_stage.active = False
        portal = self.env['liwan.helpdesk.portal']
        page = portal._liwan_reply(ticket.id, portal._liwan_issue_token(ticket), 'Any news?')
        self.assertEqual([message['body'] for message in page['messages']], ['<p>Any news?</p>'])
        self.assertEqual(self._stored(ticket.id).stage_id, self.waiting_stage)

    def test_assignee_membership_follows_the_ticket_company(self):
        ticket = self._branch_ticket()
        self.sign_in(self.supervisor, self.root)
        response = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/assign',
                            json={'assignee_id': self.colleague.id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self._stored(ticket.id).user_id, self.colleague)
        response = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/assign',
                            json={'assignee_id': self.root_supervisor.id})
        self.assertEqual((response.status_code, response.json()['field']), (422, 'assignee_id'))
        self.assertEqual(self._stored(ticket.id).user_id, self.colleague)

    def test_an_edited_assignee_follows_the_ticket_company(self):
        """The edit takes a branch-only colleague and refuses a member of the session's parent company alone."""
        ticket = self._branch_ticket()
        self.assertEqual(ticket.user_id, self.agent)
        self.sign_in(self.supervisor, self.root)
        url = f'/api/v1/helpdesk/tickets/{ticket.id}'
        response = self.api('PATCH', url, json={'assignee_id': self.colleague.id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self._stored(ticket.id).user_id, self.colleague)
        response = self.api('PATCH', url, json={'assignee_id': self.root_supervisor.id})
        self.assertEqual((response.status_code, response.json()['field']), (422, 'assignee_id'))
        self.assertEqual(self._stored(ticket.id).user_id, self.colleague)

    def test_the_reference_of_a_branch_ticket_serves_the_branch(self):
        """Working in the parent, the ticket's lists are the branch's teams and stages, never the parent's."""
        root_team = seed_team(self.env, self.root, 'Scope root support')
        root_stages = self.env['helpdesk.ticket.stage'].search([('company_id', '=', self.root.id)])
        ticket = self._branch_ticket()
        self.sign_in(self.supervisor, self.root)
        response = self.api('GET', f'/api/v1/helpdesk/reference?ticket_id={ticket.id}')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        teams = {team['id'] for team in body['teams']}
        self.assertIn(self.team.id, teams)
        self.assertNotIn(root_team.id, teams)
        stages = {stage['id'] for stage in body['stages']}
        self.assertLessEqual({self.open_stage.id, self.closed_stage.id}, stages)
        self.assertFalse(set(root_stages.ids) & stages)

    def test_the_reference_types_follow_the_role_in_the_ticket_company(self):
        """An agent of the branch alone gets the types of its ticket; a requester there gets none, whatever its parent role."""
        self.env['helpdesk.ticket.type'].create({'name': 'Scope incident'})
        requester = self._member('scope_branch_requester', self.root, [self.root, self.branch],
                                 {self.root: 'liwan_helpdesk.role_helpdesk_supervisor',
                                  self.branch: 'liwan_core.role_employee'})
        ticket = self._branch_ticket(liwan_requester_user_id=requester.id)
        for user, offered in ((self.agent, True), (requester, False)):
            with self.subTest(user=user.login):
                self.sign_in(user, self.root)
                response = self.api('GET', f'/api/v1/helpdesk/reference?ticket_id={ticket.id}')
                self.assertEqual(response.status_code, 200, response.text)
                names = [row['name'] for row in response.json()['types']]
                self.assertEqual('Scope incident' in names, offered)

    def test_an_employee_gets_no_reference_of_a_colleagues_ticket(self):
        """The ticket lookup is the desk's visibility: another employee's request is the 404 of a missing one."""
        employee = self._member('scope_branch_employee', self.branch, [self.branch],
                                {self.branch: 'liwan_core.role_employee'})
        ticket = self._branch_ticket(liwan_requester_user_id=self.colleague.id)
        own = self._branch_ticket(liwan_requester_user_id=employee.id)
        self.sign_in(employee, self.branch)
        self.assertEqual(self.api('GET', f'/api/v1/helpdesk/reference?ticket_id={own.id}').status_code, 200)
        response = self.api('GET', f'/api/v1/helpdesk/reference?ticket_id={ticket.id}')
        self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'))

    def test_a_branch_agent_keeps_its_ordinary_writes(self):
        """Answering stays a write of the branch: the agent changes its own visible ticket as today."""
        ticket = self._branch_ticket()
        self.sign_in(self.agent, self.branch)
        response = self.api('PATCH', f'/api/v1/helpdesk/tickets/{ticket.id}',
                            json={'subject': 'Branch printer is down (again)', 'priority': 'high'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['subject'], 'Branch printer is down (again)')
        self.assertEqual(response.json()['priority'], 'high')
        self.assertEqual(self._stored(ticket.id).name, 'Branch printer is down (again)')

    def test_a_hidden_ticket_stays_not_found(self):
        """A capability held elsewhere never admits a ticket outside the caller's visibility: 404, not 403."""
        ticket = self._branch_ticket()
        # The root supervisor is no member of the branch, so the ticket is out of reach of its reads and actions.
        self.sign_in(self.root_supervisor, self.root)
        base = f'/api/v1/helpdesk/tickets/{ticket.id}'
        self.assertEqual(self.api('GET', base).status_code, 404)
        response = self.api('POST', f'{base}/assign', json={'assignee_id': self.agent2.id})
        self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'))
        self.assertEqual(self._stored(ticket.id).user_id, self.agent)
