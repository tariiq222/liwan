# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

INDEXED = {
    'liwan_operation_request': ('process_id', 'requester_id'),
    'liwan_operation_event': ('request_id', 'company_id', 'actor_id'),
    'liwan_operation_process_step': ('process_id',),
}


@tagged('liwan', '-at_install', 'post_install')
class TestOperationIndexes(TransactionCase):

    def test_links_are_indexed(self):
        for table, columns in INDEXED.items():
            self.env.cr.execute('SELECT indexdef FROM pg_indexes WHERE tablename = %s', [table])
            definitions = [row[0] for row in self.env.cr.fetchall()]
            for column in columns:
                with self.subTest(table=table, column=column):
                    self.assertTrue(any(f'({column})' in definition for definition in definitions))
