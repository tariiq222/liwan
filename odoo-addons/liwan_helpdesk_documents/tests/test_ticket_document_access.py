# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Who reaches a company-visible document filed against a ticket, through the library and the ORM."""
import base64

from odoo.exceptions import AccessError

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_helpdesk.tests.common import FEATURE, LiwanHelpdeskCase

CONTENT = b'ticket file'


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
        cls._assign(cls.requester, cls.env.ref('liwan_core.role_employee'), viewer, library)
        cls.reader = cls._member('ticket_doc_reader', 'liwan_core.role_employee')
        cls._assign(cls.reader, library)
        cls.librarian = cls._member('ticket_doc_librarian', 'liwan_core.role_employee')
        cls._assign(cls.librarian, editor)
        cls.stranger = cls._member('ticket_doc_stranger', 'liwan_helpdesk.role_helpdesk_agent')
        cls._assign(cls.stranger, agent_role, editor)
        cls.viewer = cls._member('ticket_doc_viewer', 'liwan_core.role_employee')
        cls._assign(cls.viewer, viewer, editor)
        cls.team.write({'user_ids': [(4, cls.viewer.id)]})
        cls._team(cls.company, 'Another desk').write({'user_ids': [(4, cls.stranger.id)]})

    @classmethod
    def _role(cls, key, permissions):
        return cls.env['liwan.access.role'].create({
            'key': key, 'name_ar': key, 'name_en': key, 'type': 'custom', 'assignable': True,
            'permission_ids': [(6, 0, cls.env['liwan.access.permission'].search([('key', 'in', permissions)]).ids)],
        })

    @classmethod
    def _assign(cls, user, *roles):
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': role.id, 'company_id': cls.company.id} for role in roles
        ])

    def setUp(self):
        super().setUp()
        self.ticket = self.env['helpdesk.ticket'].create({
            'name': 'Printer is down', 'description': '<p>d</p>', 'company_id': self.company.id,
            'team_id': self.team.id, 'stage_id': self.team._get_applicable_stages()[:1].id,
            'user_id': self.agent.id, 'liwan_requester_user_id': self.requester.id,
        })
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
        self.assertReads(self.viewer)
        self.assertFalse(self.documents(self.viewer).browse(self.document.id)._liwan_can('write'))
        self.assertTrue(self.documents(self.viewer).browse(self.plain.id)._liwan_can('write'))
        refused = self.api('PATCH', f'/api/v1/documents/{self.document.id}', {
            'expected_revision': self.document.revision, 'name': 'Renamed',
        })
        self.assertEqual(refused.status_code, 403, refused.text)

    def test_a_closed_desk_hides_it_and_leaves_other_documents(self):
        set_probe_feature(self, key=FEATURE, enabled=False)
        self.assertHidden(self.agent)

    def test_a_retained_desk_reads_it_and_refuses_changes(self):
        set_probe_feature(self, key=FEATURE, enabled=False, retained=True)
        self.assertReads(self.agent)
        self.assertFalse(self.documents(self.agent).browse(self.document.id)._liwan_can('write'))
