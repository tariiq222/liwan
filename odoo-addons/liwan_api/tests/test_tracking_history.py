# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError
from odoo.fields import Domain
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_api.tests.common import LiwanApiCase

ALL_CHANGES = [('tracking_value_ids', '!=', False)]


@tagged('post_install', '-at_install', 'liwan')
class TestTrackingHistoryWithoutThread(LiwanApiCase):

    def test_a_record_without_a_message_thread_is_an_explicit_error(self):
        """Runs without ``mail`` too: the foundation alone loads the service and refuses, never an empty history."""
        country = self.env.ref('base.sa').with_user(self.employee)
        history = country.env['liwan.tracking.history']
        with self.assertRaisesRegex(ValueError, 'res.country has no message thread'):
            history._liwan_messages(country, Domain.TRUE, 10, 0)

    def test_the_history_of_a_record_without_a_message_thread_is_an_explicit_error(self):
        country = self.env.ref('base.sa').with_user(self.employee)
        with self.assertRaisesRegex(ValueError, 'res.country has no message thread'):
            country.env['liwan.tracking.history']._liwan_history(country, ['name'], 10, 0)


@tagged('post_install', '-at_install', 'liwan')
class TestTrackingHistory(LiwanApiCase):

    def setUp(self):
        super().setUp()
        if 'mail.message' not in self.env:
            self.skipTest('mail is not installed: no change is tracked')
        self.first = new_test_user(self.env, login='history_first', name='First owner', groups='liwan_core.group_employee')
        self.second = new_test_user(self.env, login='history_second', name='Second owner', groups='liwan_core.group_employee')
        self.partner = self._partner(name='Tracked party', user_id=self.first.id, email='old@example.test')
        self.history = self.env['liwan.tracking.history'].with_user(self.employee)

    def _partner(self, **values):
        partner = self.env['res.partner'].create(values)
        self._store_tracking()
        return partner

    def _store_tracking(self):
        """Tracked changes become messages before the commit, which a test never reaches."""
        self.env.flush_all()
        self.env.cr.precommit.run()

    def _write(self, values, partner=None, actor=None):
        (partner or self.partner).with_user(actor or self.second).sudo().write(values)
        self._store_tracking()

    def _messages(self, limit=10, offset=0):
        return self.history._liwan_messages(self.partner.with_user(self.employee), ALL_CHANGES, limit, offset)

    def _history(self, fields, limit=10, offset=0):
        return self.history._liwan_history(self.partner.with_user(self.employee), fields, limit, offset)

    def _change_names(self, page):
        return [[change['field'] for change in item['changes']] for item in page['items']]

    def test_a_change_names_its_field_and_both_values(self):
        label = self.env['ir.model.fields']._get('res.partner', 'user_id').field_description
        self._write({'user_id': self.second.id})
        self._write({'email': 'new@example.test'})
        messages, total = self._messages()
        self.assertEqual((total, messages.author_id), (2, self.second.partner_id))
        email, owner = (self.history._liwan_changes(message) for message in messages)
        self.assertEqual(owner, [{'field': 'user_id', 'label': label, 'old': 'First owner', 'new': 'Second owner'}])
        self.assertEqual([(c['field'], c['old'], c['new']) for c in email], [('email', 'old@example.test', 'new@example.test')])

    def test_the_values_of_a_field_closed_to_the_user_never_leave(self):
        self._write({'user_id': self.second.id, 'email': 'new@example.test'})
        self._write({'email': 'newer@example.test'})
        self.patch(self.env['res.partner']._fields['email'], 'groups', 'base.group_system')
        messages, total = self._messages()
        self.assertEqual(total, 2)
        self.assertEqual([[c['field'] for c in self.history._liwan_changes(m)] for m in messages], [[], ['user_id']])

    def test_pages_are_newest_first_and_share_one_total(self):
        for index in range(3):
            self._write({'email': f'step{index}@example.test'})
        first, rest, past = self._messages(limit=2), self._messages(2, 2), self._messages(2, 4)
        new_values = [self.history._liwan_changes(message)[0]['new'] for page, _total in (first, rest) for message in page]
        self.assertEqual(new_values, ['step2@example.test', 'step1@example.test', 'step0@example.test'])
        self.assertEqual([len(page) for page, _total in (first, rest, past)], [2, 1, 0])
        self.assertEqual({total for _page, total in (first, rest, past)}, {3})

    def test_an_unreadable_record_is_refused_before_any_elevated_read(self):
        foreign = self.env['res.company'].create({'name': 'History foreign company'})
        self._write({'company_id': foreign.id, 'user_id': False})
        self._write({'email': 'hidden@example.test'})
        elevated = self.startPatcher(patch.object(type(self.env['liwan.tracking.history']), '_liwan_elevated_messages'))
        with self.assertRaises(AccessError):
            self._messages()
        readable = self._partner(name='Readable party')
        with self.assertRaises(AccessError):
            self.history._liwan_messages((readable | self.partner).with_user(self.employee), ALL_CHANGES, 10, 0)
        elevated.assert_not_called()

    def test_an_elevated_record_is_refused(self):
        self._write({'email': 'new@example.test'})
        with self.assertRaises(AccessError):
            self.history._liwan_messages(self.partner.with_user(self.employee).sudo(), ALL_CHANGES, 10, 0)

    def test_an_elevated_message_is_refused(self):
        self._write({'email': 'new@example.test'})
        messages, _total = self._messages()
        self.assertEqual([change['field'] for change in self.history._liwan_changes(messages)], ['email'])
        with self.assertRaises(AccessError):
            self.history._liwan_changes(messages.sudo())

    def test_another_records_messages_are_unreachable(self):
        other = self._partner(name='Other party', email='other@example.test')
        self._write({'email': 'other-new@example.test'}, partner=other)
        self._write({'email': 'new@example.test'})
        self.assertEqual(self._messages()[1], 1)
        reader = self.partner.with_user(self.employee)
        for reaching in ([('res_id', '=', other.id)], ['|', ('res_id', '=', other.id), ('id', 'in', other.message_ids.ids)]):
            with self.subTest(domain=reaching):
                messages, total = self.history._liwan_messages(reader, reaching, 10, 0)
                self.assertEqual((messages.ids, total), ([], 0))

    def test_a_history_item_names_its_author_time_values_and_record_ids(self):
        self._write({'user_id': self.second.id})
        message = self.partner.message_ids.filtered('tracking_value_ids')
        label = self.env['ir.model.fields']._get('res.partner', 'user_id').field_description
        self.assertEqual(self._history(['user_id']), {'total': 1, 'items': [{
            'id': message.id,
            'author': {'id': self.second.partner_id.id, 'name': 'Second owner'},
            'at': iso(message.date),
            'changes': [{
                'field': 'user_id', 'label': label, 'old': 'First owner', 'new': 'Second owner',
                'old_id': self.first.id, 'new_id': self.second.id,
            }],
        }]})

    def test_an_author_whose_contact_is_closed_to_the_reader_is_none_and_the_changes_stay(self):
        foreign = self.env['res.company'].create({'name': 'History company of the departed'})
        departed = new_test_user(
            self.env, login='history_departed', name='Departed', groups='liwan_core.group_employee',
            company_id=foreign.id, company_ids=[Command.set(foreign.ids)],
        )
        departed.partner_id.company_id = foreign
        self._store_tracking()  # the messages of this set-up are not the departed user's
        self._write({'email': 'departed@example.test'}, actor=departed)
        self._write({'email': 'present@example.test'})
        present = {'id': self.second.partner_id.id, 'name': 'Second owner'}
        before = self._history(['email'])
        self.assertEqual([item['author'] for item in before['items']], [present, {'id': departed.partner_id.id, 'name': 'Departed'}])
        departed.active = False
        with self.assertRaises(AccessError):
            departed.partner_id.with_user(self.employee).check_access('read')
        after = self._history(['email'])
        self.assertEqual([item['author'] for item in after['items']], [present, None])
        self.assertEqual(after, {**before, 'items': [before['items'][0], {**before['items'][1], 'author': None}]})

    def test_an_emptied_many2one_has_no_new_id_in_the_history(self):
        self._write({'user_id': False})
        change = self._history(['user_id'])['items'][0]['changes'][0]
        self.assertEqual((change['old_id'], change['new_id']), (self.first.id, None))

    def test_a_plain_field_has_no_record_ids_in_the_history(self):
        self._write({'email': 'new@example.test'})
        change = self._history(['email'])['items'][0]['changes'][0]
        self.assertEqual((change['field'], change['old'], change['new']), ('email', 'old@example.test', 'new@example.test'))
        self.assertEqual((change['old_id'], change['new_id']), (None, None))

    def test_the_history_returns_and_counts_only_the_asked_fields(self):
        self._write({'user_id': self.second.id, 'email': 'new@example.test'})
        self._write({'email': 'newer@example.test'})
        page = self._history(['user_id'])
        self.assertEqual((self._change_names(page), page['total']), ([['user_id']], 1))
        self.assertEqual(self._history([]), {'items': [], 'total': 0})

    def test_the_history_neither_returns_nor_counts_a_field_closed_to_the_user(self):
        self._write({'user_id': self.second.id, 'email': 'new@example.test'})
        self._write({'email': 'newer@example.test'})
        self.patch(self.env['res.partner']._fields['email'], 'groups', 'base.group_system')
        self.assertEqual(self._history(['email']), {'items': [], 'total': 0})
        page = self._history(['user_id', 'email'])
        self.assertEqual((self._change_names(page), page['total']), ([['user_id']], 1))

    def test_history_pages_are_newest_first_and_share_one_total(self):
        for index in range(3):
            self._write({'email': f'step{index}@example.test'})
        first, rest, past = self._history(['email'], limit=2), self._history(['email'], 2, 2), self._history(['email'], 2, 4)
        new_values = [item['changes'][0]['new'] for page in (first, rest) for item in page['items']]
        self.assertEqual(new_values, ['step2@example.test', 'step1@example.test', 'step0@example.test'])
        self.assertEqual([len(page['items']) for page in (first, rest, past)], [2, 1, 0])
        self.assertEqual({page['total'] for page in (first, rest, past)}, {3})

    def test_the_history_of_an_unreadable_or_elevated_record_is_refused_before_any_elevated_read(self):
        foreign = self.env['res.company'].create({'name': 'History closed company'})
        hidden = self._partner(name='Closed party', company_id=foreign.id)
        elevated = self.startPatcher(patch.object(type(self.env['liwan.tracking.history']), '_liwan_elevated_messages'))
        with self.assertRaises(AccessError):
            self.history._liwan_history(self.partner.with_user(self.employee).sudo(), ['email'], 10, 0)
        with self.assertRaises(AccessError):
            self.history._liwan_history(hidden.with_user(self.employee), ['email'], 10, 0)
        elevated.assert_not_called()

    def test_the_history_never_holds_another_records_changes(self):
        other = self._partner(name='Other party', email='other@example.test')
        self._write({'email': 'other-new@example.test'}, partner=other)
        self._write({'email': 'new@example.test'})
        self.assertEqual(self._history(['email'])['total'], 1)
