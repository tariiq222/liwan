# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Who reaches a company-visible document filed against a ticket, through the library and the ORM."""
import base64

from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_helpdesk.tests.common import FEATURE, LiwanHelpdeskCase

CONTENT = b'ticket file'


@tagged('post_install', '-at_install', 'liwan')
class TicketDocumentAccessTest(LiwanHelpdeskCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.settings.visibility = 'team'
        library = cls._role('ticket_library_reader', ['documents.items.read'])
        editor = cls._role('ticket_library_editor', ['documents.items.read', 'documents.items.manage'])
        viewer = cls._role('ticket_desk_viewer', ['helpdesk.tickets.read'])
        agent_role = cls.env.ref('liwan_helpdesk.role_helpdesk_agent')
        cls._assign(cls.agent, agent_role, editor)
        cls._assign(cls.agent2, agent_role, editor)
        cls._assign(cls.manager, cls.env.ref('liwan_helpdesk.role_helpdesk_manager'), editor)
        cls._assign(cls.requester, cls.env.ref('liwan_core.role_employee'), editor)
        cls.reader = cls._member('ticket_doc_reader', 'liwan_core.role_employee')
        cls._assign(cls.reader, library)
        cls.librarian = cls._member('ticket_doc_librarian', 'liwan_core.role_employee')
        cls._assign(cls.librarian, editor)
        cls.stranger = cls._member('ticket_doc_stranger', 'liwan_helpdesk.role_helpdesk_agent')
        cls._assign(cls.stranger, agent_role, editor)
        cls.viewer = cls._member('ticket_doc_viewer', 'liwan_core.role_employee')
        cls._assign(cls.viewer, viewer, editor)
        cls.team.write({'user_ids': [(4, cls.viewer.id)]})
        cls.other_desk = cls._team(cls.company, 'Another desk')
        cls.other_desk.write({'user_ids': [(4, cls.stranger.id)]})

    @classmethod
    def _role(cls, key, permissions, company=None):
        return cls.env['liwan.access.role'].with_company(company or cls.env.company).create({
            'key': key, 'name_ar': key, 'name_en': key, 'type': 'custom', 'assignable': True,
            'permission_ids': [(6, 0, cls.env['liwan.access.permission'].search([('key', 'in', permissions)]).ids)],
        })

    @classmethod
    def _assign(cls, user, *roles, other=()):
        """``roles`` in the main company, ``other`` in the second one."""
        # One call per working company; the main one last, so the user stays in it.
        for company, held in ((cls.other_company, other), (cls.company, roles)):
            if held:
                user.company_id = company
                cls.env['liwan.access.service']._liwan_replace_assignments(
                    user, [{'role_id': role.id, 'company_id': company.id} for role in held])

    def ticket_of(self, team, **values):
        return self.env['helpdesk.ticket'].with_company(team.company_id).create({
            'name': 'Printer is down', 'description': '<p>d</p>', 'company_id': team.company_id.id,
            'team_id': team.id, 'stage_id': team._get_applicable_stages()[:1].id, **values,
        })

    def setUp(self):
        super().setUp()
        self.ticket = self.ticket_of(self.team, user_id=self.agent.id, liwan_requester_user_id=self.requester.id)
        self.document = self.env['liwan.document'].create({
            'name': 'Ticket invoice', 'company_id': self.company.id, 'visibility': 'company',
            'helpdesk_ticket_id': self.ticket.id,
        })
        self.file = self.env['liwan.document.files']._liwan_upload(
            self.document, {'name': 'invoice.txt', 'data': base64.b64encode(CONTENT).decode()}, 1,
        )
        self.plain = self.env['liwan.document'].create({
            'name': 'Ticket-free policy', 'company_id': self.company.id, 'visibility': 'company',
        })

    def documents(self, user):
        return self.env['liwan.document'].with_user(user)

    def found(self, user):
        return self.documents(user).search([('id', 'in', [self.document.id, self.plain.id])])

    def assertReads(self, user):
        self.assertIn(self.document, self.found(user), user.login)
        self.assertTrue(self.documents(user).browse(self.document.id)._liwan_can('read'), user.login)
        self.as_user(user)
        base = f'/api/v1/documents/{self.document.id}'
        listing = self.api('GET', '/api/v1/documents?q=Ticket invoice')
        self.assertEqual([item['id'] for item in listing.json()['items']], [self.document.id], listing.text)
        self.assertEqual(self.api('GET', base).status_code, 200)
        download = self.api('GET', f'{base}/files/{self.file.id}/download')
        self.assertEqual((download.status_code, download.content), (200, CONTENT), user.login)

    def assertHidden(self, user):
        self.assertEqual(self.found(user).ids, [self.plain.id], user.login)
        record = self.documents(user).browse(self.document.id)
        self.assertFalse(record._liwan_can('read'), user.login)
        with self.assertRaises(AccessError):
            record.read(['name'])
        with self.assertRaises(AccessError):
            self.env['ir.attachment'].with_user(user).browse(self.file.attachment_id.id).read(['datas'])
        self.as_user(user)
        base = f'/api/v1/documents/{self.document.id}'
        for query in ('', '?q=Ticket invoice', f'?context_kind=helpdesk.ticket&context_id={self.ticket.id}'):
            listing = self.api('GET', f'/api/v1/documents{query}')
            self.assertEqual(listing.status_code, 200, listing.text)
            self.assertNotIn(self.document.id, [item['id'] for item in listing.json()['items']], user.login)
        for path in (base, f'{base}/files', f'{base}/files/{self.file.id}/download'):
            self.assertEqual(self.api('GET', path).status_code, 404, f'{user.login} {path}')
        self.assertEqual(self.api('GET', f'/api/v1/documents/{self.plain.id}').status_code, 200, user.login)

    def test_a_library_reader_without_ticket_access_does_not_reach_it(self):
        self.assertHidden(self.reader)

    def test_a_document_manager_without_helpdesk_rights_does_not_reach_it(self):
        self.assertHidden(self.librarian)
        self.assertFalse(self.documents(self.librarian).browse(self.document.id)._liwan_can('write'))

    def test_an_agent_of_another_team_does_not_reach_it(self):
        self.assertHidden(self.stranger)
        self.assertFalse(self.documents(self.stranger).browse(self.document.id)._liwan_can('write'))

    def test_whoever_reads_the_ticket_still_reads_it(self):
        for user in (self.agent, self.agent2, self.manager, self.requester):
            self.assertReads(user)

    def test_changing_it_follows_the_ticket_write_right(self):
        self.assertTrue(self.documents(self.agent).browse(self.document.id)._liwan_can('write'))
        for user in (self.viewer, self.requester):
            self.assertReads(user)
            self.assertFalse(self.documents(user).browse(self.document.id)._liwan_can('write'), user.login)
            self.assertTrue(self.documents(user).browse(self.plain.id)._liwan_can('write'), user.login)
            refused = self.api('PATCH', f'/api/v1/documents/{self.document.id}', {
                'expected_revision': self.document.revision, 'name': 'Renamed',
            })
            self.assertEqual(refused.status_code, 403, refused.text)

    def test_a_requester_reaches_only_their_own_tickets(self):
        requester = self._member('ticket_doc_reading_requester', 'liwan_core.role_employee')
        library = self.env['liwan.access.role'].search([('key', '=', 'ticket_library_reader')])
        self._assign(requester, self.env.ref('liwan_core.role_employee'), library)
        self.ticket.liwan_requester_user_id = requester
        self.assertHidden(self.requester)
        self.assertReads(requester)

    def test_a_restricted_document_opens_by_grant_only_to_who_reaches_the_ticket(self):
        self.document.visibility = 'restricted'
        self.assertHidden(self.requester)
        for user in (self.requester, self.stranger):
            self.env['liwan.document.grant'].create({
                'document_id': self.document.id, 'user_id': user.id, 'access': 'reader',
            })
        self.assertReads(self.requester)
        self.assertHidden(self.stranger)
        self.assertHidden(self.agent2)

    def test_it_does_not_move_from_or_to_a_ticket_out_of_reach(self):
        elsewhere = self.ticket_of(self.other_desk, user_id=self.stranger.id)
        for user in (self.agent, self.stranger):
            self.as_user(user)
            refused = self.api('PATCH', f'/api/v1/documents/{self.document.id}', {
                'expected_revision': self.document.revision, 'context': {'kind': 'helpdesk.ticket', 'id': elsewhere.id},
            })
            self.assertEqual(refused.status_code, 404, f'{user.login} {refused.text}')
            self.assertEqual(self.document.helpdesk_ticket_id, self.ticket, user.login)

    def patch_context(self, user, context, document=None, **values):
        document = document or self.document
        self.as_user(user)
        return self.api('PATCH', f'/api/v1/documents/{document.id}', {
            'expected_revision': document.revision, 'context': context, **values,
        })

    def curator(self):
        """An agent of the ticket's team who also decides who reads the library's documents."""
        user = self._member('ticket_doc_curator', 'liwan_helpdesk.role_helpdesk_agent')
        self.team.write({'user_ids': [(4, user.id)]})
        access = self._role('ticket_library_curator', [
            'documents.items.read', 'documents.items.manage', 'documents.access.manage',
        ])
        self._assign(user, self.env.ref('liwan_helpdesk.role_helpdesk_agent'), access)
        return user

    def test_clearing_the_ticket_of_a_company_document_needs_the_access_right(self):
        refused = self.patch_context(self.agent, None, name='Renamed')
        self.assertEqual((refused.status_code, self.error(refused)), (403, 'forbidden'), refused.text)
        self.assertEqual((self.document.helpdesk_ticket_id, self.document.name), (self.ticket, 'Ticket invoice'))
        self.assertHidden(self.reader)
        cleared = self.patch_context(self.curator(), None)
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIsNone(cleared.json()['context'])
        self.assertFalse(self.document.helpdesk_ticket_id)
        self.assertReads(self.reader)

    def test_clearing_the_ticket_of_a_granted_document_needs_the_access_right(self):
        curator = self.curator()
        self.document.visibility = 'restricted'
        self.env['liwan.document.grant'].create([
            {'document_id': self.document.id, 'user_id': user.id, 'access': access}
            for user, access in ((self.agent, 'editor'), (curator, 'editor'), (self.stranger, 'reader'))
        ])
        refused = self.patch_context(self.agent, None)
        self.assertEqual((refused.status_code, self.error(refused)), (403, 'forbidden'), refused.text)
        self.assertEqual(self.document.helpdesk_ticket_id, self.ticket)
        self.assertHidden(self.stranger)
        cleared = self.patch_context(curator, None)
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertReads(self.stranger)

    def test_moving_to_another_ticket_needs_the_access_right(self):
        second = self.ticket_of(self.team, user_id=self.agent.id)
        context = {'kind': 'helpdesk.ticket', 'id': second.id}
        refused = self.patch_context(self.agent, context)
        self.assertEqual((refused.status_code, self.error(refused)), (403, 'forbidden'), refused.text)
        self.assertEqual(self.document.helpdesk_ticket_id, self.ticket)
        moved = self.patch_context(self.curator(), context)
        self.assertEqual(moved.status_code, 200, moved.text)
        self.assertEqual(self.document.helpdesk_ticket_id, second)

    def test_filing_or_keeping_a_ticket_needs_no_access_right(self):
        context = {'kind': 'helpdesk.ticket', 'id': self.ticket.id}
        kept = self.patch_context(self.agent, context, name='Renamed')
        self.assertEqual((kept.status_code, kept.json()['name']), (200, 'Renamed'), kept.text)
        filed = self.patch_context(self.agent, context, self.plain)
        self.assertEqual(filed.status_code, 200, filed.text)
        self.assertEqual(self.plain.helpdesk_ticket_id, self.ticket)

    def require_hr(self):
        if 'employee_id' not in self.env['liwan.document']._fields:
            self.skipTest('liwan_hr is not installed: it owns the employee and department contexts')
        set_probe_feature(self, key='hr.enabled', enabled=True)

    def test_an_employee_link_gives_way_to_a_ticket_with_the_employee_right(self):
        self.require_hr()
        employee = self.env['hr.employee'].create({'name': 'Document employee', 'company_id': self.company.id})
        document = self.env['liwan.document'].create({
            'name': 'Employee letter', 'company_id': self.company.id, 'employee_id': employee.id,
        })
        self.env['liwan.document.grant'].create([
            {'document_id': document.id, 'user_id': user.id, 'access': 'editor'} for user in (self.agent, self.agent2)
        ])
        editor = self.env['liwan.access.role'].search([('key', '=', 'ticket_library_editor')])
        staff = self._role('ticket_staff_manager', ['hr.employees.read', 'hr.employees.manage'])
        self._assign(self.agent2, self.env.ref('liwan_helpdesk.role_helpdesk_agent'), editor, staff)
        context = {'kind': 'helpdesk.ticket', 'id': self.ticket.id}
        refused = self.patch_context(self.agent, context, document)
        self.assertEqual((refused.status_code, self.error(refused)), (403, 'forbidden'), refused.text)
        self.assertEqual((document.employee_id, document.helpdesk_ticket_id.id), (employee, False))
        replaced = self.patch_context(self.agent2, context, document)
        self.assertEqual(replaced.status_code, 200, replaced.text)
        self.assertEqual((document.employee_id.id, document.helpdesk_ticket_id), (False, self.ticket))

    def test_a_ticket_gives_way_to_a_department_with_the_access_and_department_rights(self):
        self.require_hr()
        department = self.env['hr.department'].create({'name': 'Maintenance', 'company_id': self.company.id})
        context = {'kind': 'hr.department', 'id': department.id}
        editor = self.env['liwan.access.role'].search([('key', '=', 'ticket_library_editor')])
        departments = self._role('ticket_department_reader', ['hr.departments.read'])
        self._assign(self.agent, self.env.ref('liwan_helpdesk.role_helpdesk_agent'), editor, departments)
        curator = self.curator()
        for user in (self.agent, curator):
            refused = self.patch_context(user, context)
            self.assertEqual((refused.status_code, self.error(refused)), (403, 'forbidden'), refused.text)
            self.assertEqual((self.document.helpdesk_ticket_id, self.document.department_id.id), (self.ticket, False))
        access = self.env['liwan.access.role'].search([('key', '=', 'ticket_library_curator')])
        self._assign(curator, self.env.ref('liwan_helpdesk.role_helpdesk_agent'), access, departments)
        replaced = self.patch_context(curator, context)
        self.assertEqual(replaced.status_code, 200, replaced.text)
        self.assertEqual((self.document.helpdesk_ticket_id.id, self.document.department_id), (False, department))

    def test_nothing_is_filed_against_a_ticket_out_of_reach(self):
        context = {'kind': 'helpdesk.ticket', 'id': self.ticket.id}
        with self.assertRaises(ApiError) as caught:
            self.documents(self.stranger).create({'name': 'Planted', 'helpdesk_ticket_id': self.ticket.id})
        self.assertEqual(caught.exception.status, 404)
        self.as_user(self.stranger)
        refused = self.api('POST', '/api/v1/documents', {'name': 'Planted', 'context': context})
        self.assertEqual(refused.status_code, 404, refused.text)
        self.assertFalse(self.env['liwan.document'].search([('name', '=', 'Planted')]))

    def test_an_archived_ticket_keeps_the_same_readers(self):
        self.ticket.active = False
        self.assertReads(self.agent)
        self.assertHidden(self.stranger)

    def test_a_second_active_company_needs_the_desk_right_there(self):
        user = self._member('ticket_doc_two_companies', 'liwan_core.role_employee')
        user.company_ids = [(4, self.other_company.id)]
        agent_role = self.env.ref('liwan_helpdesk.role_helpdesk_agent')
        editor = self.env['liwan.access.role'].search([('key', '=', 'ticket_library_editor')])
        # A custom role belongs to one company.
        other_editor = self._role('ticket_library_editor_two', ['documents.items.read', 'documents.items.manage'],
                                  company=self.other_company)
        self.other_team.write({'user_ids': [(4, user.id)]})
        ticket = self.ticket_of(self.other_team)
        document = self.env['liwan.document'].with_company(self.other_company).create({
            'name': 'Branch invoice', 'company_id': self.other_company.id, 'visibility': 'company',
            'helpdesk_ticket_id': ticket.id,
        })

        def found(current, second):
            model = self.documents(user).with_context(allowed_company_ids=[current.id, second.id])
            return model.search([('id', 'in', [self.document.id, document.id])])

        self._assign(user, agent_role, editor, other=[other_editor])
        self.assertFalse(found(self.other_company, self.company))
        self._assign(user, agent_role, editor, other=[agent_role, other_editor])
        self.assertEqual(found(self.other_company, self.company).ids, [document.id])
        # The library lists the current company only; the second one adds no ticket document to it.
        self.assertNotIn(document, found(self.company, self.other_company))

    def test_a_closed_desk_hides_it_and_leaves_other_documents(self):
        set_probe_feature(self, key=FEATURE, enabled=False)
        self.assertHidden(self.agent)
        self.assertHidden(self.requester)

    def test_a_retained_desk_reads_it_and_refuses_changes(self):
        set_probe_feature(self, key=FEATURE, enabled=False, retained=True)
        self.assertReads(self.agent)
        self.assertReads(self.requester)
        self.assertFalse(self.documents(self.agent).browse(self.document.id)._liwan_can('write'))

    def files_seen(self, user):
        """The file through the DMS record rule, whose domain Odoo caches per user."""
        return self.env['dms.file'].with_user(user).search([('id', '=', self.file.id)])

    def test_joining_and_leaving_a_team_reaches_the_cached_file_rule(self):
        self.assertFalse(self.files_seen(self.stranger))
        self.team.write({'user_ids': [(4, self.stranger.id)]})
        self.assertTrue(self.files_seen(self.stranger))
        self.team.write({'user_ids': [(3, self.stranger.id)]})
        self.assertFalse(self.files_seen(self.stranger))
        self.stranger.write({'helpdesk_team_ids': [(4, self.team.id)]})
        self.assertTrue(self.files_seen(self.stranger))
        self.team.active = False
        self.assertFalse(self.files_seen(self.stranger))

    def set_visibility(self, mode, user):
        self.settings.visibility = mode
        # A real request starts with an empty record cache; this one test transaction keeps these computed fields.
        user.invalidate_recordset([
            'liwan_helpdesk_own_company_ids', 'liwan_helpdesk_team_company_ids', 'liwan_helpdesk_all_company_ids',
        ])

    def test_a_visibility_change_reaches_the_cached_file_rule(self):
        self.assertFalse(self.files_seen(self.stranger))
        self.set_visibility('all', self.stranger)
        self.assertTrue(self.files_seen(self.stranger))
        self.set_visibility('team', self.stranger)
        self.assertFalse(self.files_seen(self.stranger))
