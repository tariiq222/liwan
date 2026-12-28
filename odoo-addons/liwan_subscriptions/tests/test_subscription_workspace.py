# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What a subscription says about its workspace: the chosen address, the administrator's login and the customer's logo."""
import importlib.util
from datetime import timedelta
from pathlib import Path

from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import SUBSCRIPTIONS, SubscriptionEventsCase
from .logo_images import SVG, WEBP, damage, opened, picture, stored
from odoo.addons.liwan_subscriptions.models import subscription_workspace
from odoo.addons.liwan_subscriptions.models.integration_registry import (
    SNAPSHOT_PERSONAL,
)
from odoo.addons.liwan_subscriptions.models.subscription_workspace import (
    LOGO_MAX_BYTES,
    encode_logo,
)
from odoo.addons.liwan_subscriptions.serializers.snapshot import dump_snapshot

ANNOUNCE = Path(__file__).resolve().parents[1] / 'migrations' / '19.0.1.5.0' / 'post-announce-logos.py'
ORIGIN = 'https://liwan.example.sa'
SNAPSHOT_KEYS = [
    'id', 'revision', 'external_ref', 'customer', 'company_profile', 'admin', 'lines', 'cycle', 'status', 'founding_ends_on',
    'renewal_date', 'covered_until', 'delivery_state', 'customer_portal_url', 'updated_at',
]


@tagged('post_install', '-at_install', 'liwan')
class TestWorkspaceTerms(SubscriptionEventsCase):

    def deliver(self, subscription, state='delivered'):
        subscription._liwan_write({'delivery_state': state})

    def test_the_shared_addresses_are_accepted_and_refused(self):
        """The contracts package runs the same list."""
        cases = self.read_fixture('cases/workspace-slugs')
        self.assertTrue(cases['accepted'] and cases['refused'])
        subscription = self.make()
        for case in cases['accepted']:
            with self.subTest(given=case['given']):
                subscription._liwan_edit({'workspace_slug': case['given']}, 'address')
                self.assertEqual(subscription.workspace_slug, case['kept'])
        for given in cases['refused']:
            with self.subTest(refused=given):
                self.refused(lambda given=given: subscription._liwan_edit({'workspace_slug': given}, 'address'), 422, 'invalid', field='workspace_slug')
        self.refused(lambda: self.make(workspace_slug='a_b'), 422, 'invalid', field='workspace_slug')

    def test_a_snapshot_names_the_address_only_when_one_was_chosen(self):
        plain = self.make()
        self.assertEqual(list(self.events(plain)[0]['data']), SNAPSHOT_KEYS, 'the snapshot of a subscription without an address is unchanged')
        self.assertIsNone(self.events(plain)[0]['data']['company_profile']['logo_url'])
        chosen = self.make(workspace_slug=' Rowad ')
        data = self.events(chosen)[0]['data']
        self.assertEqual((data['workspace_slug'], sorted(data)), ('rowad', sorted([*SNAPSHOT_KEYS, 'workspace_slug'])))
        chosen._liwan_edit({'workspace_slug': None}, 'let it be generated')
        self.assertEqual(list(self.events(chosen)[-1]['data']), SNAPSHOT_KEYS)

    def test_a_change_of_the_address_is_one_revision_and_the_log_does_not_quote_it(self):
        subscription = self.make()
        subscription._liwan_edit({'workspace_slug': 'rowad-trading'}, 'the customer asked')
        self.assertEqual([(item['data']['revision'], item['data'].get('workspace_slug')) for item in self.events(subscription)], [(1, None), (2, 'rowad-trading')])
        subscription._liwan_edit({'workspace_slug': 'Rowad-Trading '}, 'the same one')
        self.assertEqual(subscription.revision, 2)
        self.assertEqual(subscription.log_ids.filtered(lambda row: row.kind == 'edit').mapped('detail'), ['workspace_slug changed'])

    def test_the_address_is_fixed_once_the_workspace_is_delivered(self):
        subscription = self.make(workspace_slug='rowad')
        for state in ('failed', 'pending'):
            self.deliver(subscription, state)
            subscription._liwan_edit({'workspace_slug': f'rowad-{state}'}, 'another one')
            self.assertEqual(subscription.workspace_slug, f'rowad-{state}')
        self.deliver(subscription)
        for slug in ('rowad-2', None):
            self.refused(lambda slug=slug: subscription._liwan_edit({'workspace_slug': slug}, 'too late'), 409, 'conflict', reason='frozen')
        subscription._liwan_edit({'workspace_slug': 'rowad-pending', 'admin_name': 'Mona'}, 'the same address changes nothing')
        self.assertEqual((subscription.workspace_slug, subscription.admin_name), ('rowad-pending', 'Mona'))

    def test_the_routes_take_and_return_the_address(self):
        body = {
            'customer_id': self.new_party().id, 'lines': [{'product_id': self.crm.id, 'quantity': 1}],
            'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa',
        }
        created = self.call(self.manage_only, 'POST', SUBSCRIPTIONS, {**body, 'workspace_slug': 'Rowad'})
        item = f'{SUBSCRIPTIONS}/{created["id"]}'
        self.assertEqual(created['workspace_slug'], 'rowad')
        self.assertIsNone(self.call(self.manage_only, 'PATCH', item, {'reason': 'x', 'workspace_slug': None, 'expected_revision': created['revision']})['workspace_slug'])
        for bad in ('a_b', 7):
            with self.subTest(bad=bad):
                answer = self.call(self.manage_only, 'PATCH', item, {'reason': 'x', 'workspace_slug': bad, 'expected_revision': created['revision'] + 1}, expect=422)
                self.assertEqual((answer['code'], answer['field']), ('invalid', 'workspace_slug'))
        other = self.call(self.manage_only, 'POST', SUBSCRIPTIONS, {**body, 'customer_id': self.new_party().id})
        self.assertIsNone(other['workspace_slug'])

    def test_whoever_edits_the_other_terms_chooses_the_address_and_nobody_else(self):
        subscription = self.make()
        item = f'{SUBSCRIPTIONS}/{subscription.id}'
        for user in (self.reader, self.activate_only, self.end_only, self.settings_only, self.outsider):
            for change in ({'workspace_slug': 'rowad'}, {'admin_name': 'Mona'}):
                with self.subTest(user=user.login, change=change):
                    self.assertEqual(self.call(user, 'PATCH', item, {'reason': 'x', 'expected_revision': subscription.revision, **change}, expect=403)['code'], 'forbidden')
        for change in ({'workspace_slug': 'rowad'}, {'admin_name': 'Mona'}):
            subscription.invalidate_recordset(['revision'])
            self.call(self.manage_only, 'PATCH', item, {'reason': 'x', 'expected_revision': subscription.revision, **change})

    # ---- the administrator's login ----

    def test_a_new_login_is_an_email_the_control_plane_accepts(self):
        longest = f'{"a" * 64}@{"b" * 32}.sa'
        self.assertEqual(len(longest), 100)
        for given, kept in (
            (' Sara@Rowad.Example.SA ', 'sara@rowad.example.sa'), (longest, longest), ("o'neil+x@a-b.example.sa", "o'neil+x@a-b.example.sa"),
        ):
            with self.subTest(given=given):
                self.assertEqual(self.make(admin_login=given).admin_login, kept)
        for bad in (
            'sara', 'a' + longest, 'sara@localhost', 'Sara <sara@rowad.example.sa>', 'sara@rowad.example.sa, b@c.sa', 'a..b@rowad.sa',
            'سارة@rowad.example.sa', 'sara@rowad.example.sa\n.', '.a@rowad.sa', '',
        ):
            with self.subTest(bad=bad):
                self.refused(lambda bad=bad: self.make(admin_login=bad), 422, 'invalid', field='admin_login')

    def test_a_subscription_with_an_older_login_stays_writable(self):
        subscription = self.make()
        subscription._liwan_write({'admin_login': 'Sara.Admin'})
        subscription._liwan_edit({'admin_login': 'Sara.Admin', 'admin_name': 'Mona', 'workspace_slug': 'rowad'}, 'the form sends every field')
        self.assertEqual((subscription.admin_login, subscription.admin_name, subscription.workspace_slug), ('Sara.Admin', 'Mona', 'rowad'))
        self.refused(lambda: subscription._liwan_edit({'admin_login': 'sara.admin'}, 'changed'), 422, 'invalid', field='admin_login')
        subscription._liwan_edit({'admin_login': 'sara@rowad.example.sa'}, 'corrected')
        self.assertEqual(subscription.admin_login, 'sara@rowad.example.sa')

    # ---- the erase ----

    def test_an_erase_leaves_the_address_and_the_logo_nowhere(self):
        party = self.new_party()
        party.image_1920 = stored(picture())
        subscription = self.make(party=party, workspace_slug='rowad-trading')
        subscription._liwan_end('over')
        hooks = self.env['liwan.customers.privacy.hooks']
        sheet = next(sheet for sheet in hooks._liwan_subject_export(party) if sheet['key'] == 'subscriptions')
        self.assertEqual(dict(zip(sheet['header'], sheet['rows'][0]))['workspace_slug'], 'rowad-trading')
        before = self.events(subscription)
        self.assertEqual({item['data']['workspace_slug'] for item in before}, {'rowad-trading'})
        self.assertTrue(all(item['data']['company_profile']['logo_url'] for item in before))
        self.assertTrue(subscription._liwan_logo())
        service = self.env['liwan.customers.privacy.service']
        service._liwan_erase(party.id, service._liwan_erase_preview(party.id)['token'], party.name, 'the customer asked')
        self.env.invalidate_all()
        self.assertFalse(subscription.workspace_slug)
        *stored_before, newer = self.events(subscription)
        self.assertEqual([item['data']['workspace_slug'] for item in stored_before], [None] * len(before), 'the key stays, its value goes')
        self.assertNotIn('workspace_slug', newer['data'])
        self.assertEqual({item['data']['company_profile']['logo_url'] for item in (*stored_before, newer)}, {None})
        self.assertIsNone(subscription._liwan_logo())

    def test_a_snapshot_without_a_declared_personal_value_is_still_refused(self):
        """Only the address may be missing from what an event declares as personal."""
        subscription = self.make()
        definition = self.env['liwan.integration.registry']._liwan_event_type_map()['subscription.updated']
        self.assertEqual(definition['personal'], SNAPSHOT_PERSONAL)
        check = self.env['liwan.integration.event']._liwan_check_personal
        data = dump_snapshot(subscription)
        check(definition, data, subscription.partner_id)
        with self.assertRaisesRegex(Exception, 'customer_portal_url'):
            check(definition, {key: value for key, value in data.items() if key != 'customer_portal_url'}, subscription.partner_id)

    # ---- the delivery reasons of the founding ----

    def test_the_seller_reads_why_the_founding_waits_until_a_report_says_no_more(self):
        """A held founding is still ``pending``: the reason is all the seller sees of it."""
        subscription = self.make(workspace_slug='rowad')
        for minutes, reason in enumerate(('workspace_slug_unavailable', None)):
            subscription._liwan_apply_delivery('pending', self.moment + timedelta(minutes=minutes), reason=reason)
            detail = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/{subscription.id}')
            self.assertEqual((detail['delivery_state'], detail['delivery_reason'], detail['workspace_slug']), ('pending', reason, 'rowad'))


@tagged('post_install', '-at_install', 'liwan')
class TestWorkspaceLogo(SubscriptionEventsCase):

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].set_param('web.base.url', ORIGIN)

    def logo_url(self, subscription):
        return dump_snapshot(subscription)['company_profile']['logo_url']

    def with_image(self, content, **kwargs):
        party = self.new_party()
        party.image_1920 = stored(content)
        return self.make(party=party, **kwargs)

    def test_a_customer_with_an_image_has_the_address_of_the_logo_route(self):
        for image_format in ('PNG', 'JPEG'):
            with self.subTest(image_format):
                subscription = self.with_image(picture(image_format))
                expected = f'{ORIGIN}/api/v1/integration/subscriptions/{subscription.id}/logo'
                self.assertEqual(self.events(subscription)[0]['data']['company_profile']['logo_url'], expected)
        self.env['ir.config_parameter'].set_param('web.base.url', f'{ORIGIN}/')
        self.assertEqual(self.logo_url(subscription), expected)
        self.env['ir.config_parameter'].set_param('web.base.url', 'not an address')
        self.assertIsNone(self.logo_url(subscription), 'without a public address there is no route to name')

    def test_an_image_that_is_no_png_or_jpeg_is_no_logo(self):
        for name, content in (('svg', SVG), ('gif', picture('GIF')), ('webp', WEBP)):
            with self.subTest(name):
                subscription = self.with_image(content)
                self.assertTrue(subscription.partner_id.image_1920)
                self.assertEqual((self.logo_url(subscription), subscription._liwan_logo()), (None, None))

    def test_a_broken_image_never_fails_the_snapshot(self):
        subscription = self.with_image(picture())
        damage(subscription.partner_id)
        self.assertTrue(self.logo_url(subscription))
        with mute_logger('odoo.addons.liwan_subscriptions.models.subscription_workspace'):
            self.assertIsNone(subscription._liwan_logo())
        subscription._liwan_edit({'admin_name': 'Mona'}, 'still editable')

    def test_every_change_of_the_image_is_one_revision(self):
        party = self.new_party()
        subscription = self.make(party=party)
        for content in (picture(), picture('JPEG'), False):
            party.image_1920 = content and stored(content)
        events = [(item['data']['revision'], bool(item['data']['company_profile']['logo_url'])) for item in self.events(subscription)]
        self.assertEqual(events, [(1, False), (2, True), (3, True), (4, False)])
        party.image_1920 = False
        self.assertEqual(subscription.revision, 4)

    # ---- the encoding ----

    def test_a_logo_is_written_again_and_scaled_down_until_it_fits(self):
        for image_format, mode, options in (('PNG', 'RGBA', {}), ('PNG', 'RGB', {}), ('JPEG', 'RGB', {'quality': 95})):
            with self.subTest(image_format=image_format, mode=mode):
                source = picture(image_format, (1024, 1000), mode, noise=True, **options)
                self.assertGreater(len(source), LOGO_MAX_BYTES)
                content = encode_logo(source, image_format)
                self.assertLessEqual(len(content), LOGO_MAX_BYTES)
                image = opened(content)
                self.assertEqual(image.format, image_format)
                self.assertAlmostEqual(image.width / image.height, 1024 / 1000, delta=0.05)

    def test_a_small_logo_keeps_its_size_and_loses_what_is_not_the_picture(self):
        source = picture(size=(60, 30), icc_profile=b'colours' * 100_000) + b'<script>alert(1)</script>'
        content = encode_logo(source, 'PNG')
        image = opened(content)
        self.assertEqual((image.size, image.getpixel((5, 5))), ((60, 30), (255, 0, 0)))
        self.assertNotIn('icc_profile', image.info)
        self.assertNotIn(b'script', content)
        self.assertLess(len(content), 1000)
        source = picture('JPEG', (60, 30), comment='taken by Sara')
        self.assertIn(b'taken by Sara', source)
        content = encode_logo(source, 'JPEG')
        self.assertEqual((opened(content).size, b'taken by Sara' in content), ((60, 30), False))

    def test_every_pixel_mode_of_the_two_types_is_written(self):
        for image_format, mode in (('PNG', '1'), ('PNG', 'L'), ('PNG', 'LA'), ('PNG', 'P'), ('PNG', 'I;16'), ('JPEG', 'L'), ('JPEG', 'CMYK')):
            with self.subTest(image_format=image_format, mode=mode):
                self.assertEqual(opened(encode_logo(picture(image_format, mode=mode), image_format)).size, (40, 20))

    def test_what_cannot_be_read_is_no_logo_and_the_log_does_not_quote_it(self):
        whole = picture()
        for name, source in (('text', b'no image at all'), ('signature alone', whole[:20]), ('garbage after it', whole[:20] + bytes(200)), ('empty', b'')):
            with self.subTest(name), self.assertLogs(subscription_workspace.__name__, 'WARNING') as logged:
                self.assertIsNone(encode_logo(source, 'PNG'))
                self.assertRegex(logged.output[0], r'subscription logo not readable \(\w+\)$')

    # ---- the upgrade ----

    def announce(self, version='19.0.1.4.0'):
        """Run the script as an upgrade does: while the module is ``to upgrade``."""
        self.env['ir.module.module'].search([('name', '=', 'liwan_subscriptions')]).state = 'to upgrade'
        # The list of installed modules is cached; an upgrade starts without it.
        self.addCleanup(self.env.registry.clear_cache, 'stable')
        self.env.flush_all()
        self.env.registry.clear_cache('stable')
        spec = importlib.util.spec_from_file_location('announce_logos', ANNOUNCE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def test_the_upgrade_raises_once_the_revision_of_every_customer_with_an_image(self):
        party = self.new_party()
        party.image_1920 = stored(picture())
        ended = self.make(party=party)
        ended._liwan_end('over')
        archived, plain = self.with_image(picture('JPEG')), self.make()
        archived.partner_id.active = False
        subscriptions = ended | archived | plain | self.make(party=party)
        # As the version before stored them: a revision of last year.
        self.env.flush_all()
        self.env.cr.execute("UPDATE liwan_subscription SET revised_at = '2020-01-01' WHERE id IN %s", (tuple(subscriptions.ids),))
        self.env.invalidate_all()
        revisions = subscriptions.mapped('revision')
        emitted = len(self.events())
        self.announce(version=None)
        self.assertEqual(subscriptions.mapped('revision'), revisions, 'a new database has nothing to announce')
        self.announce()
        raised = [1, 1, 0, 1]
        self.assertEqual(subscriptions.mapped('revision'), [old + more for old, more in zip(revisions, raised)])
        self.assertEqual(plain.revised_at.year, 2020)
        self.assertEqual(len(self.events()), emitted, 'an upgrade emits no event')
        since = self.moment - timedelta(seconds=1)
        pulled, total = self.env['liwan.subscription']._liwan_pull_snapshots(since, 0, 200)
        self.assertEqual((pulled, total), ((subscriptions - plain).sorted('id'), 3), 'the pull brings what was raised')
        self.assertTrue(all(self.logo_url(subscription) for subscription in pulled))
        self.announce()
        self.assertEqual(subscriptions.mapped('revision'), [old + more for old, more in zip(revisions, raised)])
