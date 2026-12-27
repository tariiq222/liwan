# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path

from odoo import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_crm.tests.common import LiwanCrmCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

BASE = '/api/v1/crm/opportunities/{}/meetings'
BOTH = ['crm.leads.read', 'crm.leads.work', 'meetings.read', 'meetings.create']
SHAPE_KEYS = {'id', 'name', 'meeting_date', 'state', 'location', 'project'}


@tagged('post_install', '-at_install', 'liwan')
class TestOpportunityMeetings(LiwanCrmCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rep = cls.custom_user('crm_meet_rep', BOTH)
        cls.rep2 = cls.custom_user('crm_meet_rep2', BOTH)
        cls.lead = cls.make_lead(cls.rep)
        cls.other_lead = cls.make_lead(cls.rep)

    def as_rep(self):
        return self.as_user(self.rep)

    def create(self, lead, **body):
        return self.api('POST', BASE.format(lead.id), {'name': 'Demo', 'meeting_date': '2026-11-20', **body})

    def test_create_then_list_the_meetings_of_one_opportunity(self):
        self.as_rep()
        created = self.create(self.lead, location='Riyadh', attendee_ids=[self.rep2.id])
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        self.assertLessEqual(SHAPE_KEYS, set(body))
        self.assertEqual((body['name'], body['meeting_date'], body['location']), ('Demo', '2026-11-20', 'Riyadh'))
        meeting = self.env['liwan.meeting.minute'].browse(body['id'])
        self.assertEqual((meeting.lead_id, meeting.organizer_id, meeting.attendee_ids), (self.lead, self.rep, self.rep2))
        self.assertEqual(self.create(self.other_lead, name='Other').status_code, 201)
        self.env['liwan.meeting.minute'].with_user(self.rep).create({'name': 'Unlinked', 'meeting_date': '2026-11-21'})
        listed = self.api('GET', BASE.format(self.lead.id))
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(set(listed.json()), {'items', 'total'})
        self.assertEqual([item['id'] for item in listed.json()['items']], [body['id']])
        self.assertEqual(listed.json()['total'], 1)
        self.assertEqual(self.api('GET', BASE.format(self.lead.id) + '?limit=1&offset=1').json()['items'], [])

    def test_the_link_cannot_be_forged_through_the_body(self):
        self.as_rep()
        for field in ('lead_id', 'project_id', 'series_id', 'minutes_form'):
            response = self.create(self.lead, **{field: self.other_lead.id})
            self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), field)

    def test_the_same_validation_as_the_meetings_route_applies(self):
        self.as_rep()
        blank = self.create(self.lead, name=' ')
        self.assertEqual((blank.status_code, blank.json()['field']), (422, 'name'))
        outsider_attendee = self.create(self.lead, attendee_ids=[999999999])
        self.assertEqual(outsider_attendee.status_code, 422, outsider_attendee.text)

    @classmethod
    def make_support(cls):
        """The vendor support account, while the tenant keeps support access on."""
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        return new_test_user(
            cls.env, login='crm_meet_support', password='crm_meet_support_pass_123', name='Support', groups='liwan_core.group_vendor_support',
            company_id=cls.env.company.id, company_ids=[Command.set(cls.env.company.ids)],
        )

    def test_a_meeting_support_plans_from_a_lead_is_organized_by_its_agent(self):
        support = self.make_support()
        self.as_user(support)
        created = self.create(self.lead)
        self.assertEqual((created.status_code, created.json()['organizer']['id']), (201, self.rep.id), created.text)
        meeting = self.env['liwan.meeting.minute'].browse(created.json()['id'])
        self.assertNotIn(support, meeting._liwan_participant_users())
        for lead in (self.make_lead(), self.make_lead(support)):
            refused = self.create(lead)
            self.assertEqual((refused.status_code, refused.json()['field']), (422, 'organizer_id'), refused.text)
            self.assertFalse(self.env['liwan.meeting.minute'].search([('lead_id', '=', lead.id)]))

    def test_support_named_by_text_is_refused_like_its_id(self):
        support = self.make_support()
        named = str(support.id)
        self.as_rep()
        for field, value in (
            ('secretary_id', support.id), ('secretary_id', named), ('secretary_id', [named]),
            ('attendee_ids', support.id), ('attendee_ids', named), ('attendee_ids', [support.id]),
            ('attendee_ids', [named]), ('attendee_ids', [str(self.rep2.id), named]),
        ):
            with self.subTest(field=field, value=value):
                refused = self.create(self.lead, **{field: value})
                self.assertEqual((refused.status_code, refused.json()['field']), (422, field), refused.text)
                self.assertEqual(refused.json()['details'], {'reason': 'crm_meeting_person_not_eligible'})
        self.assertFalse(self.env['liwan.meeting.minute'].search([('lead_id', '=', self.lead.id)]))
        # The meetings application reads text ids, so one of another person still passes, and one that is no id does not.
        created = self.create(self.lead, secretary_id=str(self.rep2.id), attendee_ids=[str(self.rep2.id)])
        self.assertEqual(created.status_code, 201, created.text)
        for field, value in (('secretary_id', 'x'), ('attendee_ids', ['x']), ('attendee_ids', [None])):
            refused = self.create(self.lead, **{field: value})
            self.assertEqual((refused.status_code, refused.json()['field']), (422, field), refused.text)

    def test_support_takes_no_part_in_a_meeting_of_a_lead(self):
        support = self.make_support()
        for user in (self.rep, support):
            self.as_user(user)
            for field, value in (('secretary_id', support.id), ('attendee_ids', [self.rep2.id, support.id])):
                with self.subTest(user=user.login, field=field):
                    refused = self.create(self.lead, **{field: value})
                    self.assertEqual((refused.status_code, refused.json()['field']), (422, field), refused.text)
                    self.assertEqual(refused.json()['details'], {'reason': 'crm_meeting_person_not_eligible'})
        self.assertFalse(self.env['liwan.meeting.minute'].search([('lead_id', '=', self.lead.id)]))

    def migrate(self):
        path = Path(__file__).parents[1] / 'migrations' / '19.0.1.0.1' / 'post-vendor-support-participants.py'
        spec = importlib.util.spec_from_file_location('post_vendor_support_participants', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '19.0.1.0.0')
        self.env.cr.precommit.run()
        self.env.invalidate_all()

    def test_the_migration_takes_support_out_of_the_open_meetings_of_a_lead(self):
        support = self.make_support()
        Meeting = self.env['liwan.meeting.minute']
        values = {
            'meeting_date': '2026-11-20', 'organizer_id': self.rep.id, 'secretary_id': support.id,
            'attendee_ids': [Command.set((self.rep2 | support).ids)],
        }
        open_one = Meeting.create({
            **values, 'name': 'Open', 'lead_id': self.lead.id, 'start_datetime': '2026-11-20 09:00:00', 'end_datetime': '2026-11-20 10:00:00',
        })
        done = Meeting.create({**values, 'name': 'Done', 'lead_id': self.lead.id})
        done.write({'state': 'confirmed'})
        done.write({'state': 'done'})
        unlinked = Meeting.create({**values, 'name': 'Not of a lead'})
        for record in (open_one, open_one.calendar_event_id):
            record.message_subscribe(partner_ids=support.partner_id.ids)
        for _run in range(2):
            self.migrate()
            self.assertEqual((open_one.secretary_id.ids, open_one.attendee_ids, open_one.organizer_id), ([], self.rep2, self.rep))
            self.assertNotIn(support.partner_id, open_one.message_partner_ids)
            event = open_one.calendar_event_id
            self.assertNotIn(support.partner_id, event.partner_ids | event.message_partner_ids)
            for kept in (done, unlinked):
                self.assertEqual((kept.secretary_id, kept.attendee_ids), (support, self.rep2 | support), kept.name)

    def held_meeting(self, support, organizer=None, state='draft', company=None, **values):
        """A meeting of an opportunity where support is the secretary, an attendee and the responsible of a recommendation."""
        company = company or self.company
        lead = self.make_lead(company=company)
        meeting = self.env['liwan.meeting.minute'].with_company(company).create({
            'name': 'Held', 'meeting_date': '2026-11-20', 'lead_id': lead.id, 'company_id': company.id,
            'organizer_id': (organizer or self.rep).id, 'secretary_id': support.id,
            'attendee_ids': [Command.set((self.rep2 | support).ids)],
            'resolution_ids': [
                Command.create({'name': name, 'responsible_id': user.id, 'deadline': '2026-12-01'})
                for name, user in (('Of support', support), ('Of the attendee', self.rep2))
            ],
            **values,
        })
        for step in {'done': ('confirmed', 'done')}.get(state, (state,)):
            if step != 'draft':
                meeting.state = step
        self.env.cr.precommit.run()
        return meeting

    def people(self, meeting):
        """Who organizes, writes and attends MEETING, and who answers for its two recommendations, archived people included."""
        meeting = meeting.with_context(active_test=False)
        return (
            meeting.organizer_id, meeting.secretary_id, meeting.attendee_ids,
            meeting.resolution_ids.sorted('id').mapped(lambda resolution: resolution.responsible_id.id),
        )

    def assert_migrated_once(self, meeting, expected):
        """The migration leaves MEETING with the EXPECTED people, and a second run changes and logs nothing."""
        self.migrate()
        self.assertEqual(self.people(meeting), expected)
        log = meeting.message_ids | meeting.resolution_ids.message_ids
        self.migrate()
        self.assertEqual(self.people(meeting), expected)
        self.assertEqual(meeting.message_ids | meeting.resolution_ids.message_ids, log)

    def test_the_organizer_takes_over_the_recommendations_of_support(self):
        support, nobody = self.make_support(), self.env['res.users']
        schedule = {'start_datetime': '2026-11-20 09:00:00', 'end_datetime': '2026-11-20 10:00:00'}
        for state, values in (('draft', schedule), ('confirmed', {})):
            with self.subTest(state=state):
                meeting = self.held_meeting(support, state=state, **values)
                finished = meeting.resolution_ids.sorted('id')[0]
                finished.state = 'done'
                self.assert_migrated_once(meeting, (self.rep, nobody, self.rep2, [self.rep.id, self.rep2.id]))
                self.assertEqual((meeting.state, finished.state), (state, 'done'))
                for record in (meeting, finished):
                    self.assertIn(support.name, record.message_ids.tracking_value_ids.mapped('old_value_char'))
                event = meeting.calendar_event_id
                self.assertEqual(event.partner_ids, ((self.rep | self.rep2) if values else nobody).partner_id)
                self.assertEqual(event.attendee_ids.partner_id, event.partner_ids)

    def test_an_attendee_takes_over_the_recommendations_in_a_meeting_support_organizes(self):
        support = self.make_support()
        meeting = self.held_meeting(
            support, organizer=support, start_datetime='2026-11-20 09:00:00', end_datetime='2026-11-20 10:00:00',
        )
        nobody = self.env['res.users']
        self.assert_migrated_once(meeting, (support, nobody, self.rep2, [self.rep2.id, self.rep2.id]))
        self.assertEqual(meeting.calendar_event_id.partner_ids, (support | self.rep2).partner_id)

    def test_an_attendee_takes_over_the_recommendations_in_a_meeting_without_an_organizer(self):
        support, nobody = self.make_support(), self.env['res.users']
        superuser = self.env.ref('base.user_root')
        held, free, filled = (self.held_meeting(support) for _index in range(3))
        free.resolution_ids.filtered(lambda resolution: resolution.responsible_id == support).unlink()
        self.env.flush_all()
        # The column refuses it today; a database whose constraint could not be set may still hold one.
        self.env.cr.execute('ALTER TABLE liwan_meeting_minute ALTER COLUMN organizer_id DROP NOT NULL')
        self.env.cr.execute('UPDATE liwan_meeting_minute SET organizer_id = NULL WHERE id = ANY(%s)', [(held | free).ids])
        # What Odoo makes of an empty organizer while it loads the addon, before the script runs.
        self.env.cr.execute('UPDATE liwan_meeting_minute SET organizer_id = %s WHERE id = %s', [superuser.id, filled.id])
        self.env.invalidate_all()
        self.assert_migrated_once(held, (nobody, nobody, self.rep2, [self.rep2.id, self.rep2.id]))
        self.assert_migrated_once(filled, (superuser, nobody, self.rep2, [self.rep2.id, self.rep2.id]))
        self.assert_migrated_once(free, (nobody, nobody, self.rep2, [self.rep2.id]))

    def test_a_closed_meeting_keeps_support_and_its_recommendations(self):
        support = self.make_support()
        for state in ('done', 'cancelled'):
            for organizer in (self.rep, support):
                with self.subTest(state=state, organizer=organizer.login):
                    meeting = self.held_meeting(support, organizer=organizer, state=state)
                    self.assert_migrated_once(
                        meeting, (organizer, support, self.rep2 | support, [support.id, self.rep2.id]),
                    )

    def test_the_recommendations_skip_an_organizer_who_left(self):
        support, nobody = self.make_support(), self.env['res.users']
        for left in ('archived', 'moved'):
            with self.subTest(left=left):
                organizer = self.custom_user(f'crm_meet_{left}', BOTH)
                meeting = self.held_meeting(support, organizer=organizer)
                self.env.flush_all()
                if left == 'archived':
                    self.env.cr.execute('UPDATE res_users SET active = false WHERE id = %s', [organizer.id])
                else:
                    self.env.cr.execute('DELETE FROM res_company_users_rel WHERE user_id = %s', [organizer.id])
                self.env.invalidate_all()
                self.assert_migrated_once(meeting, (organizer, nobody, self.rep2, [self.rep2.id, self.rep2.id]))

    def meeting_manager(self):
        """Assigns opportunities and opens meetings; named after ``self.manager``, who opens none."""
        return self.custom_user('zz_crm_meet_manager', [*BOTH, 'crm.leads.assign'])

    def test_the_recommendations_go_to_someone_who_can_open_the_meeting(self):
        support, nobody = self.make_support(), self.env['res.users']
        service = self.env['liwan.access.service']
        self.assertFalse(service._liwan_has_capability(self.manager, 'meetings.read', company=self.company))
        attended = self.held_meeting(support, organizer=self.manager)
        unopened = self.held_meeting(support, organizer=self.manager, attendee_ids=[Command.set(support.ids)], resolution_ids=[
            Command.create({'name': 'Of support', 'responsible_id': support.id, 'deadline': '2026-12-01'}),
        ])
        opener = self.meeting_manager()
        with self.assertLogs('post_vendor_support_participants', 'INFO') as logs:
            self.migrate()
        self.assertEqual(self.people(attended), (self.manager, nobody, self.rep2, [self.rep2.id, self.rep2.id]))
        self.assertEqual(self.people(unopened), (self.manager, nobody, opener, [opener.id]))
        for meeting, successor in ((attended, self.rep2), (unopened, opener)):
            line = f'user {successor.id} answers for the recommendations of vendor support in meeting {meeting.id}'
            self.assertTrue(any(entry.endswith(line) for entry in logs.output), logs.output)

    def test_people_who_left_never_stop_the_migration(self):
        """An ordinary write of these meetings fails on somebody else: an archived person, one who left the company, a
        responsible person outside the meeting, a company the superuser does not belong to. With nobody left in the meeting a
        manager of the opportunities joins it and takes over; a company without one leaves support in its place."""
        support, nobody = self.make_support(), self.env['res.users']
        manager = self.meeting_manager()
        support.company_ids = [Command.link(self.other_company.id)]
        (self.rep | self.rep2).company_ids = [Command.link(self.other_company.id)]
        schedule = {'start_datetime': '2026-11-20 09:00:00', 'end_datetime': '2026-11-20 10:00:00'}
        meeting = self.held_meeting(support, **schedule)
        unmanaged = self.held_meeting(support, company=self.other_company, **schedule)
        outside = self.held_meeting(support, secretary_id=False)
        self.env.flush_all()
        self.env.cr.execute(
            'DELETE FROM liwan_meeting_attendee_rel WHERE meeting_id = %s AND user_id = ANY(%s)',
            [outside.id, (support | self.rep2).ids],
        )
        self.env.cr.execute('UPDATE res_users SET active = false WHERE id = %s', [self.rep2.id])
        self.env.cr.execute(
            'DELETE FROM res_company_users_rel WHERE user_id = %s OR (user_id = %s AND cid = %s)',
            [self.rep.id, self.env.ref('base.user_root').id, self.other_company.id],
        )
        self.env.invalidate_all()
        self.env.registry.clear_cache()
        with self.assertLogs('post_vendor_support_participants', 'WARNING') as logs:
            self.assert_migrated_once(meeting, (self.rep, nobody, self.rep2 | manager, [manager.id, self.rep2.id]))
            self.assert_migrated_once(outside, (self.rep, nobody, manager, [manager.id, self.rep2.id]))
            self.assert_migrated_once(unmanaged, (self.rep, support, self.rep2 | support, [support.id, self.rep2.id]))
        self.assertTrue(any(f'in meeting {unmanaged.id}' in line for line in logs.output))
        event = meeting.calendar_event_id.with_context(active_test=False)
        self.assertEqual(event.partner_ids, (self.rep | self.rep2 | manager).partner_id)
        self.assertIn(manager.partner_id, event.attendee_ids.partner_id)

    def test_support_follows_no_meeting_of_a_lead_and_no_event_of_it(self):
        support = self.make_support()
        self.as_user(support)
        created = self.create(self.lead, start_datetime='2026-11-20T09:00:00Z', end_datetime='2026-11-20T10:00:00Z')
        self.assertEqual(created.status_code, 201, created.text)
        meeting = self.env['liwan.meeting.minute'].browse(created.json()['id'])
        self.assertTrue(meeting.calendar_event_id)
        self.assertNotIn(support.partner_id, meeting.message_partner_ids | meeting.calendar_event_id.message_partner_ids)

    def test_each_closed_feature_refuses_both_routes(self):
        for key in ('crm.enabled', 'meetings.enabled'):
            with self.subTest(feature=key):
                set_probe_feature(self, key=key, enabled=False)
                self.as_rep()
                for method in ('GET', 'POST'):
                    response = self.api(method, BASE.format(self.lead.id), {'name': 'x'} if method == 'POST' else None)
                    self.assertEqual(response.status_code, 403, (key, method))
                    self.assertEqual(response.json()['code'], 'feature_not_included', (key, method))
                set_probe_feature(self, key=key, enabled=True)
        self.assertEqual(self.as_rep().api('GET', BASE.format(self.lead.id)).status_code, 200)

    def test_both_applications_capabilities_are_needed(self):
        self.set_visibility('all')
        cases = {
            'crm_meet_only_crm': ['crm.leads.read', 'crm.leads.work'],
            'crm_meet_only_meetings': ['meetings.read', 'meetings.create'],
            'crm_meet_read_only': ['crm.leads.read', 'meetings.read'],
            'crm_meet_crm_read_meet_create': ['crm.leads.read', 'meetings.read', 'meetings.create'],
        }
        for login, keys in cases.items():
            user = self.custom_user(login, keys)
            self.as_user(user)
            listed = self.api('GET', BASE.format(self.lead.id))
            created = self.create(self.lead)
            for response, method in ((listed, 'GET'), (created, 'POST')):
                allowed = method == 'GET' and login in ('crm_meet_read_only', 'crm_meet_crm_read_meet_create')
                self.assertEqual(response.status_code, 200 if allowed else 403, (login, method, response.text))
                if not allowed:
                    self.assertEqual(response.json()['code'], 'forbidden', (login, method))
        self.assertEqual(self.env['liwan.meeting.minute'].search_count([('lead_id', '=', self.lead.id)]), 0)

    def test_an_agent_cannot_add_a_meeting_to_another_agents_opportunity(self):
        self.set_visibility('all')
        self.as_user(self.rep2)
        self.assertEqual(self.api('GET', BASE.format(self.lead.id)).status_code, 200)
        refused = self.create(self.lead)
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'), refused.text)
        self.assertEqual(self.env['liwan.meeting.minute'].search_count([('lead_id', '=', self.lead.id)]), 0)

    def test_an_archived_opportunity_takes_no_new_meeting(self):
        lead = self.make_lead(self.rep)
        lead.active = False
        self.as_rep()
        refused = self.create(lead)
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'lead_id'), refused.text)

    def test_an_opportunity_the_caller_cannot_see_is_not_found(self):
        self.as_user(self.rep2)
        hidden = self.api('GET', BASE.format(self.lead.id))
        missing = self.api('GET', BASE.format(999999999))
        self.assertEqual((hidden.status_code, hidden.content), (404, missing.content))
        refused = self.create(self.lead)
        self.assertEqual(refused.status_code, 404, refused.text)
        self.assertEqual(self.env['liwan.meeting.minute'].search_count([('lead_id', '=', self.lead.id)]), 0)

    def test_a_meeting_stays_private_to_its_participants(self):
        self.as_rep()
        body = self.create(self.lead).json()
        self.as_user(self.rep2)
        self.set_visibility('all')
        listed = self.api('GET', BASE.format(self.lead.id))
        self.assertEqual((listed.status_code, listed.json()['items'], listed.json()['total']), (200, [], 0))
        self.assertTrue(self.env['liwan.meeting.minute'].browse(body['id']).exists())

    def test_deleting_the_opportunity_keeps_the_meeting_and_clears_the_link(self):
        lead = self.make_lead(self.rep)
        self.as_rep()
        meeting_id = self.create(lead).json()['id']
        lead.unlink()
        meeting = self.env['liwan.meeting.minute'].browse(meeting_id)
        self.assertTrue(meeting.exists())
        self.assertFalse(meeting.lead_id)
