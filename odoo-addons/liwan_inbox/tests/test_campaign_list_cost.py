# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Campaign list permissions keep recipient existence checks bounded per page."""
from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .campaign_common import CampaignCase
from odoo.addons.liwan_inbox.models.campaign import EDITABLE_STATES
from odoo.addons.liwan_inbox.serializers.campaigns import dump_campaigns


@tagged('post_install', '-at_install', 'liwan', 'liwan_campaign_list_cost')
class TestCampaignListCost(CampaignCase):

    def make_recipient(self, campaign, dispatched=False):
        return self.env['liwan.inbox.campaign.recipient'].create({
            'campaign_id': campaign.id, 'contact_id': self.make_contact().id,
            'dispatched_at': fields.Datetime.now() if dispatched else False,
        })

    def expected_can(self, campaigns):
        """The existing per-record predicate, including the running short circuit."""
        Recipient = campaigns.env['liwan.inbox.campaign.recipient']
        return [
            (campaign.state in EDITABLE_STATES, campaign.state != 'running' and not Recipient.search_count([
                ('campaign_id', '=', campaign.id), ('dispatched_at', '!=', False),
            ], limit=1))
            for campaign in campaigns
        ]

    def actual_can(self, campaigns):
        campaigns = campaigns.with_prefetch(campaigns._ids)
        campaigns.invalidate_recordset(['can_edit', 'can_delete'])
        return [(campaign.can_edit, campaign.can_delete) for campaign in campaigns]

    def test_list_checks_do_not_add_one_query_per_campaign(self):
        campaigns = self.env['liwan.inbox.campaign']
        for index in range(12):
            campaign = self.make_campaign(name=f'Cost campaign {index}')
            self.make_recipient(campaign, dispatched=index % 2 == 0)
            campaigns |= campaign
        campaigns = campaigns.with_user(self.campaigns_only)
        self.env.flush_all()

        def query_count(records):
            # Warm ordinary fields, related references and access caches before measuring
            # this compute through the actual list serializer.
            dump_campaigns(records)
            records.invalidate_recordset(['can_edit', 'can_delete'])
            start = self.cr.sql_log_count
            items = dump_campaigns(records)
            queries = self.cr.sql_log_count - start
            self.assertEqual([item['id'] for item in items], records.ids)
            self.assertEqual(
                [(item['can_edit'], item['can_delete']) for item in items], self.expected_can(records),
            )
            return queries

        small, large = query_count(campaigns[:3]), query_count(campaigns)
        self.assertLessEqual(large - small, 1, (small, large))

    def test_state_dispatch_and_frozen_statistics_preserve_the_predicate(self):
        campaigns = self.env['liwan.inbox.campaign']
        expected = []
        for state in ('draft', 'scheduled', 'running', 'paused', 'done', 'cancelled'):
            for dispatched in (False, True):
                for frozen in (False, True):
                    campaign = self.make_campaign(
                        state=state, stats_frozen=frozen, frozen_total=9, frozen_sent=9,
                    )
                    self.make_recipient(campaign, dispatched=dispatched)
                    campaigns |= campaign
                    expected.append((state in EDITABLE_STATES, state != 'running' and not dispatched))
        campaigns = campaigns.with_user(self.campaigns_only)
        self.assertEqual(self.expected_can(campaigns), expected)
        self.assertEqual(self.actual_can(campaigns), expected)
        self.assertEqual(self.actual_can(campaigns[:1]), expected[:1])
        self.assertEqual(self.actual_can(campaigns.browse()), [])

    def test_frozen_sent_statistics_without_recipients_still_allow_deletion(self):
        campaign = self.make_campaign(state='done', stats_frozen=True, frozen_total=9, frozen_sent=9)
        campaign = campaign.with_user(self.campaigns_only)
        self.assertEqual(self.actual_can(campaign), [(False, True)])

    def test_recipient_record_rules_are_applied_to_the_existence_check(self):
        visible = self.make_campaign()
        hidden = self.make_campaign()
        self.make_recipient(visible, dispatched=True)
        self.make_recipient(hidden, dispatched=True)
        self.env['ir.rule'].create({
            'name': 'Hide one campaign recipient in list cost test',
            'model_id': self.env['ir.model']._get_id('liwan.inbox.campaign.recipient'),
            'domain_force': repr([('campaign_id', '!=', hidden.id)]),
        })
        campaigns = (visible | hidden).with_user(self.campaigns_only)
        self.assertEqual(self.expected_can(campaigns), [(True, False), (True, True)])
        self.assertEqual(self.actual_can(campaigns), [(True, False), (True, True)])

    def test_recipient_read_acl_is_required_only_for_non_running_campaigns(self):
        self.env['ir.model.access'].create({
            'name': 'Campaign-only read in list cost test',
            'model_id': self.env['ir.model']._get_id('liwan.inbox.campaign'),
            'group_id': self.env.ref('base.group_user').id, 'perm_read': True,
        })
        running = self.make_campaign(state='running').with_user(self.outsider)
        self.assertEqual(self.actual_can(running), [(False, False)])
        draft = self.make_campaign().with_user(self.outsider)
        with self.assertRaises(AccessError):
            self.expected_can(draft)
        with self.assertRaises(AccessError):
            self.actual_can(draft)
        with self.assertRaises(AccessError):
            self.actual_can(running | draft)
        paused = self.make_campaign(state='paused').with_user(self.outsider)
        with self.assertRaises(AccessError):
            self.expected_can(draft | paused)
        with self.assertRaises(AccessError):
            self.actual_can(draft | paused)

    def test_parent_read_rules_do_not_make_dispatched_campaigns_deletable(self):
        visible = self.make_campaign()
        hidden = self.make_campaign()
        self.make_recipient(hidden, dispatched=True)
        campaigns = (visible | hidden).with_user(self.campaigns_only)
        # The original predicate can inspect an already-loaded state even after a
        # read-only rule excludes that parent; its recipient rule remains separate.
        campaigns.fetch(['state'])
        self.env['ir.rule'].create({
            'name': 'Hide one campaign parent from reads in list cost test',
            'model_id': self.env['ir.model']._get_id('liwan.inbox.campaign'),
            'domain_force': repr([('id', '!=', hidden.id)]),
            'perm_read': True, 'perm_write': False, 'perm_create': False, 'perm_unlink': False,
        })
        self.assertNotIn(hidden.id, campaigns.search([('id', 'in', campaigns.ids)]).ids)
        self.assertEqual(self.expected_can(campaigns), [(True, True), (True, False)])
        self.assertEqual(self.actual_can(campaigns), [(True, True), (True, False)])
        hidden = hidden.with_user(self.campaigns_only)
        hidden.invalidate_recordset(['can_edit', 'can_delete'])
        with self.assertRaises(ValidationError):
            hidden.unlink()

    def test_transient_campaigns_do_not_count_their_origin_or_in_memory_recipients(self):
        origin = self.make_campaign(state='paused')
        self.make_recipient(origin, dispatched=True)
        Campaign = self.env['liwan.inbox.campaign'].with_user(self.campaigns_only)
        transient = Campaign.new({
            'state': 'draft', 'recipient_ids': [Command.create({
                'contact_id': self.make_contact().id, 'dispatched_at': fields.Datetime.now(),
            })],
        })
        from_origin = Campaign.new({'state': 'paused'}, origin=origin)
        running = Campaign.new({'state': 'running'})
        records = Campaign.browse([transient.id, from_origin.id, running.id])
        # Odoo 19 warns when the existing predicate receives a NewId domain value.
        with mute_logger('odoo.domains'):
            self.assertEqual(self.expected_can(records), [(True, True), (True, True), (False, False)])
            self.assertEqual(self.actual_can(records), [(True, True), (True, True), (False, False)])
