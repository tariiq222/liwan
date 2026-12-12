# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
from unittest.mock import patch

from odoo.sql_db import Cursor
from odoo.tests import tagged

from .catalog_common import LiwanCatalogCase, image_bytes


def record_queries():
    """(context manager, statements): records every SQL statement the ORM executes inside it."""
    statements = []
    execute = Cursor.execute

    def recorded(cursor, query, params=None, log_exceptions=None):
        statements.append(query.code if hasattr(query, 'code') else str(query))
        return execute(cursor, query, params, log_exceptions)

    return patch.object(Cursor, 'execute', recorded), statements


@tagged('post_install', '-at_install', 'liwan')
class TestPublicImage(LiwanCatalogCase):

    def setUp(self):
        super().setUp()
        self.item = self.make_item(self.make_catalog())

    def fetch(self, item_id=None, token=None):
        return self.url_open(f'/api/v1/public/inbox/catalog/images/{item_id or self.item.id}/{token or self.item.image_token}')

    def test_the_image_is_served_with_the_right_token_and_no_session(self):
        response = self.fetch()
        self.assertEqual((response.status_code, response.headers['Content-Type']), (200, 'image/png'))
        self.assertIn('max-age', response.headers['Cache-Control'])
        self.assertEqual(response.content[:8], b'\x89PNG\r\n\x1a\n')

    def test_a_wrong_token_answers_404_without_reading_the_image(self):
        # A9-F7: the token is compared first, so a wrong-token flood costs one item lookup and never reads or
        # decodes `image_1024` (a large binary column) before refusing.
        self.env.flush_all()
        recorder, statements = record_queries()
        with recorder:
            self.assertEqual(self.fetch(token='wrong').status_code, 404)
        self.assertFalse([sql for sql in statements if 'image_1024' in sql])
        self.assertFalse([
            sql for sql in statements if 'product_template' in sql or 'product_product' in sql
        ], 'the product is read only after the token matches')

    def test_an_item_without_a_token_answers_the_same_404_as_a_wrong_token_without_reading_the_image(self):
        wrong = self.fetch(token='wrong')
        # A NULL token reads as False (an empty string would not reproduce the 500). The column is NOT NULL, so the
        # constraint is dropped inside the test transaction; PostgreSQL DDL is transactional, so the rollback restores it.
        self.env.flush_all()
        self.env.cr.execute('ALTER TABLE liwan_inbox_catalog_item ALTER COLUMN image_token DROP NOT NULL')
        self.env.cr.execute('UPDATE liwan_inbox_catalog_item SET image_token = NULL WHERE id = %s', [self.item.id])
        self.item.invalidate_recordset(['image_token'])
        self.assertFalse(self.item.image_token)
        recorder, statements = record_queries()
        with recorder:
            response = self.fetch(token='anything')
        self.assertEqual((response.status_code, response.content), (wrong.status_code, wrong.content))
        self.assertEqual(response.status_code, 404)
        self.assertFalse([
            sql for sql in statements if 'image_1024' in sql or 'product_template' in sql or 'product_product' in sql
        ])

    def test_other_formats_are_converted_to_png(self):
        self.product.image_1920 = base64.b64encode(image_bytes(fmt='GIF'))
        self.assertEqual(self.fetch().headers['Content-Type'], 'image/png')

    def test_a_wrong_token_an_unknown_or_unlisted_or_deleted_item_is_a_404(self):
        self.assertEqual(self.fetch(token='wrong').status_code, 404)
        self.assertEqual(self.fetch(item_id=self.item.id + 999).status_code, 404)
        self.item.listed = False
        self.assertEqual(self.fetch().status_code, 404)
        self.item.listed = True
        self.item.active = False
        self.assertEqual(self.fetch().status_code, 404)

    def test_the_token_rotates_when_the_image_changes(self):
        token = self.item.image_token
        self.product.product_tmpl_id.image_1920 = base64.b64encode(image_bytes((700, 700)))
        self.item.invalidate_recordset()
        self.assertEqual(self.fetch(token=token).status_code, 404)
        self.assertEqual(self.fetch().status_code, 200)
