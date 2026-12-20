# Part of Odoo. See LICENSE file for full copyright and licensing details.
from base64 import b64encode
from io import BytesIO

from PIL import Image

from odoo.exceptions import ValidationError
from odoo.tests import new_test_user, tagged

from .test_read_only_excess import ExcessCase
from odoo.addons.base.models.assetsbundle import AssetsBundle
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

MIB = 1048576
FILE_BYTES = 2 * MIB


@tagged('post_install', '-at_install', 'liwan')
class TestStorageLimit(ExcessCase):

    def _files(self):
        baseline = self.service._liwan_count_storage_bytes()
        limit = -(-baseline // MIB) + 2
        values = [
            {'name': f'F{index}.txt', 'raw': bytes([65 + index]) * FILE_BYTES, 'mimetype': 'text/plain',
             'public': index == 2}
            for index in range(3)
        ]
        files = self.env['ir.attachment'].create(values)
        self.assertEqual(len(set(files.mapped('create_date'))), 1)
        return limit, files

    def test_storage_retains_the_oldest_prefix_and_checks_warm_binary_access(self):
        limit, (oldest, middle, newest) = self._files()
        self.assertEqual(len(newest.raw), FILE_BYTES)
        self.assertTrue(newest.datas)
        self._set_limit('storage.limit_mb', limit)
        self.assertEqual((oldest.liwan_over_storage_limit, middle.liwan_over_storage_limit, newest.liwan_over_storage_limit),
                         (False, True, True))
        self.assertGreater(self.service._liwan_count_usage('storage.limit_mb'), limit)
        self.assertEqual(self.service._liwan_over_limit_storage_bytes(), 2 * FILE_BYTES)
        self.assertEqual(self.service._liwan_excess_counts()['storage.limit_mb'], 4)
        self.assertEqual(newest.read(['name', 'file_size'])[0]['file_size'], FILE_BYTES)
        self.assertTrue(newest.with_context(bin_size=True).datas)
        self.assertEqual(len(newest.raw), FILE_BYTES)
        self.assertTrue(newest.datas)
        with self.assertRaises(LiwanAccessRule) as refused:
            self.env['ir.attachment'].create({'name': 'over.txt', 'raw': b'z' * FILE_BYTES})
        self.assertEqual(refused.exception.code, 'feature_not_included')
        self.assertTrue(self.service._liwan_excess_is_settled())
        oldest.unlink()
        self.assertFalse(middle.liwan_over_storage_limit)
        self.assertTrue(newest.liwan_over_storage_limit)
        self._set_limit('storage.limit_mb', limit + 2)
        self.assertEqual(len(newest.raw), FILE_BYTES)
        self.assertTrue(self.service._liwan_excess_is_settled())

    def test_canonical_company_logo_survives_zero_quota_but_private_avatar_does_not(self):
        stream = BytesIO()
        Image.new('RGB', (24, 24), (10, 100, 240)).save(stream, format='PNG')
        logo = b64encode(stream.getvalue())
        company = self.record.root_company_id
        company.write({'logo': logo})
        avatar = self.env['res.partner'].create({'name': 'Personal avatar', 'image_1920': logo})
        Attachment = self.env['ir.attachment']
        backing = Attachment.search([
            ('res_model', '=', 'res.partner'), ('res_field', '=', 'image_1920'),
            ('res_id', '=', company.partner_id.id),
        ])
        personal = Attachment.search([
            ('res_model', '=', 'res.partner'), ('res_field', '=', 'image_1920'),
            ('res_id', '=', avatar.id),
        ])
        self.assertGreater(backing.file_size, 0)
        self.assertGreater(personal.file_size, 0)
        self._set_limit('storage.limit_mb', 0)
        self.assertFalse(backing.liwan_over_storage_limit)
        self.assertTrue(personal.liwan_over_storage_limit)
        company.invalidate_recordset(['logo'])
        company.partner_id.invalidate_recordset(['image_1920'])
        self.assertTrue(company.logo)
        self.assertTrue(self.service._liwan_excess_is_settled())

    def test_native_language_flags_remain_available_when_storage_is_exhausted(self):
        flags = self.env['ir.attachment'].search([
            ('res_model', '=', 'res.lang'), ('res_field', '=', 'flag_image'), ('file_size', '>', 0),
        ])
        self.assertTrue(flags)
        self._set_limit('storage.limit_mb', 0)
        self.assertFalse(any(flags.mapped('liwan_over_storage_limit')))
        languages = self.env['res.lang'].browse(flags.mapped('res_id'))
        languages.invalidate_recordset(['flag_image', 'flag_image_url'])
        self.assertTrue(any(languages.mapped('flag_image_url')))

    def test_native_generated_web_asset_can_be_saved_at_zero_quota(self):
        self._set_limit('storage.limit_mb', 0)
        gross = self.service._liwan_count_storage_bytes()
        asset = AssetsBundle('liwan.storage.fixture', [], env=self.env).save_attachment('css', 'body { color: red; }')
        self.assertEqual(asset.raw, b'body { color: red; }')
        self.assertFalse(asset.liwan_over_storage_limit)
        self.assertGreater(self.service._liwan_count_storage_bytes(), gross)
        with self.assertRaises(LiwanAccessRule):
            self.env['ir.attachment'].create({'name': 'root private file', 'raw': b'data'})

    def test_attachment_rejects_direct_storage_fields_and_url_with_existing_bytes(self):
        Attachment = self.env['ir.attachment']
        attachment = Attachment.create({'name': 'content.txt', 'raw': b'first payload', 'mimetype': 'text/plain'})
        with self.assertRaises(ValidationError):
            Attachment.create({'name': 'database input', 'db_datas': b'unsupported'})
        with self.assertRaises(ValidationError):
            Attachment.create({'name': 'noncanonical raw input', 'raw': memoryview(b'unsupported')})
        with self.assertRaises(ValidationError):
            attachment.write({'db_datas': b'unsupported'})
        with self.assertRaises(ValidationError):
            attachment.write({'type': 'url', 'url': 'https://example.test/file'})
        self.assertEqual((attachment.type, attachment.raw, attachment.file_size), ('binary', b'first payload', 13))
        attachment.write({'type': 'url', 'url': 'https://example.test/file', 'raw': False})
        self.assertEqual((attachment.type, attachment.file_size), ('url', 0))
        self.assertFalse(attachment.raw)

    def test_storage_planning_visits_every_batch_and_keeps_total_exact(self):
        Attachment = self.env['ir.attachment']
        files = Attachment.create([
            {'name': f'Batch file {index}', 'raw': b'xx', 'mimetype': 'text/plain'}
            for index in range(260)
        ])
        self._set_limit('storage.limit_mb', 0)
        over_limit, _mark, _clear, total = self.service._liwan_storage_plan()
        self.assertTrue(set(files.ids) <= over_limit)
        self.assertGreaterEqual(total, 520)
        self.assertTrue(all(files.mapped('liwan_over_storage_limit')))
        self.assertTrue(self.service._liwan_excess_is_settled())

    def test_storage_blocks_a_file_whose_creator_was_deleted(self):
        creator = new_test_user(self.env, login='storage_deleted_creator', groups='liwan_core.group_employee')
        attachment = self._write_as(creator).with_env(self.env)
        self.assertEqual(attachment.create_uid, creator)
        creator.unlink()
        attachment.invalidate_recordset(['create_uid'])
        self.assertFalse(attachment.create_uid)

        self._set_limit('storage.limit_mb', 0)
        self.assertTrue(attachment.liwan_over_storage_limit)
        self.assertEqual(attachment.read(['file_size'])[0]['file_size'], 10)
        self.assertEqual(attachment.raw, b'x' * 10)
        self.assertTrue(self.service._liwan_excess_is_settled())

    def test_storage_proof_checks_flags_before_advertising_settlement(self):
        limit, files = self._files()
        self._set_limit('storage.limit_mb', limit)
        self.assertEqual(self.service._liwan_excess_capabilities(), {'users.limit', 'branches.extra_limit', 'storage.limit_mb'})
        self.service._liwan_apply_flags(files[-1], {'liwan_over_storage_limit': False})
        self.assertFalse(self.service._liwan_excess_is_settled())
        self.assertTrue(self.service._liwan_settle_excess())
        self.assertTrue(self.service._liwan_excess_is_settled())
