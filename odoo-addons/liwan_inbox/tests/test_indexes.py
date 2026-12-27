# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install', 'liwan')
class TestInboxIndexes(TransactionCase):

    def index_definition(self, name):
        self.env.cr.execute('SELECT indexdef FROM pg_indexes WHERE indexname = %s', [name])
        row = self.env.cr.fetchone()
        return row[0] if row else ''

    def test_list_and_thread_indexes(self):
        self.assertIn('(company_id, last_message_at DESC NULLS LAST, id DESC)',
                      self.index_definition('liwan_inbox_conversation_liwan_list_idx'))
        self.assertIn('(conversation_id, date, id)', self.index_definition('liwan_inbox_message_liwan_thread_idx'))
        self.assertIn('WHERE (partner_id IS NOT NULL)', self.index_definition('liwan_inbox_contact__partner_id_index'))

    def test_search_indexes(self):
        searched = (('liwan.inbox.contact', 'name'), ('liwan.inbox.contact', 'phone'), ('liwan.inbox.message', 'body'))
        for model, field in searched:
            self.assertEqual(self.env[model]._fields[field].index, 'trigram', f'{model}.{field}')
            table = self.env[model]._table
            self.assertIn('gin_trgm_ops', self.index_definition(f'{table}__{field}_index'), f'{model}.{field}')

    def test_the_thread_composite_replaces_the_conversation_index(self):
        self.assertFalse(self.index_definition('liwan_inbox_message__conversation_id_index'))
