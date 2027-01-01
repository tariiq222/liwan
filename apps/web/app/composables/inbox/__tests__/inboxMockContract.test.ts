import { beforeEach, describe, expect, it } from 'vitest'
import {
  InboxAudienceListSchema, InboxBoardLayoutSchema, InboxAudienceMemberListSchema, InboxAudienceSchema, InboxCampaignListSchema, InboxCampaignPreviewSchema, InboxCampaignRecipientListSchema,
  InboxCampaignSchema, InboxCampaignSettingsSchema, InboxCampaignTestResultSchema, InboxChannelSendingSchema, InboxContactImportResultSchema, InboxContactMarketingSchema,
  InboxAutomationChannelListSchema, InboxAttachmentSchema, InboxCannedReplyListSchema, InboxChannelAccountListSchema, InboxChannelListSchema, InboxChannelSchema, InboxChannelWorkListSchema, InboxConversationCountsSchema, InboxConversationDetailSchema, InboxConversationListSchema,
  InboxBusinessProfileSchema, InboxChannelAlertListSchema, InboxCostReportSchema, InboxReportBreakdownSchema, InboxReportOverviewSchema,
  InboxTemplateAnalyticsDetailSchema, InboxTemplateAnalyticsListSchema, InboxChannelAutomationSchema, InboxTeamListSchema, InboxTeamSchema, InboxFlowListSchema,
  InboxFlowPreviewSchema, InboxFlowSchema, InboxFlowSubmissionListSchema, InboxTeamWorkingHoursSchema, InboxMessageListSchema, InboxRefSchema, InboxRefListSchema,
  InboxRuleListSchema, InboxRuleSchema, InboxRuleTestResultSchema, InboxWorkingHoursSchema, InboxMessageSchema, InboxSettingsSchema, InboxAgentListSchema, InboxAgentSchema, InboxAgentShiftsSchema,
  InboxTagListSchema, InboxTemplateListSchema, InboxTemplateSchema, InboxCatalogItemListSchema, InboxCatalogItemSchema, InboxCatalogListSchema,
  InboxCatalogPickItemListSchema, InboxCatalogSchema, InboxChannelCommerceSchema,
  InboxOrderCheckoutResultSchema, InboxOrderListSchema, InboxOrderSchema,
  InboxTikTokShortcutEnableResultSchema, InboxTikTokShortcutListSchema, InboxTikTokSyncAnswerSchema,
  InboxEventListSchema, InboxEventSchema, InboxPresetPreviewSchema, ApiErrorSchema, CustomerConflictDetailsSchema,
  ConversationOpportunityAnswerSchema, CrmOpportunityRefSchema, InboxChannelCrmSettingsSchema,
  InboxAgentShiftSourceSchema, InboxShiftOwnershipSchema, InboxShiftRequestSchema,
} from '@liwan/contracts'
import { inboxPreviewData, resetInboxPreview, setInboxConnectionAppId } from '../../../../e2e/inbox-ui-preview-data.mjs'
import { crmPreviewData, crmPreviewWrite } from '../../../../e2e/crm-ui-preview-data.mjs'

const call = (method: string, target: string, body: object = {}) => {
  const url = new URL(target, 'http://localhost')
  return inboxPreviewData(method, url.pathname, url, body) as { status: number; body: unknown }
}

// The audit mock serves the inbox pages; every shape it answers must be one the contract accepts.
describe('inbox audit mock', () => {
  beforeEach(() => resetInboxPreview())

  it('serves contract-valid lists and details', () => {
    expect(InboxConversationListSchema.parse(call('GET', '/api/v1/inbox/conversations').body).total).toBe(6)
    expect(InboxConversationDetailSchema.parse(call('GET', '/api/v1/inbox/conversations/1').body).can_reply).toBe(true)
    expect(InboxMessageListSchema.parse(call('GET', '/api/v1/inbox/conversations/1/messages').body).items.length).toBeGreaterThan(0)
    expect(InboxCannedReplyListSchema.parse(call('GET', '/api/v1/inbox/canned-replies').body).total).toBe(2)
    expect(InboxTemplateListSchema.parse(call('GET', '/api/v1/inbox/channels/1/templates').body).total).toBe(8)
    expect(InboxTagListSchema.parse(call('GET', '/api/v1/inbox/tags').body).total).toBe(3)
    expect(InboxTeamListSchema.parse(call('GET', '/api/v1/inbox/teams').body).total).toBe(2)
    expect(InboxSettingsSchema.parse(call('GET', '/api/v1/settings/inbox').body).visibility_policy).toBe('team')
    expect(InboxChannelListSchema.parse(call('GET', '/api/v1/inbox/channels').body).total).toBe(2)
    expect(InboxChannelWorkListSchema.parse(call('GET', '/api/v1/inbox/channels/work').body).items.map(item => item.kind)).toEqual(['whatsapp', 'tiktok'])
    expect(InboxRefSchema.parse(call('GET', '/api/v1/inbox/channels/1/ref').body).id).toBe(1)
    const failed = InboxEventListSchema.parse(call('GET', '/api/v1/inbox/channels/1/events?state=failed').body)
    expect(failed.items.map(event => [event.id, event.state, event.attempts])).toEqual([[901, 'failed', 5]])
    expect(InboxEventSchema.parse(call('POST', '/api/v1/inbox/events/901/retry').body).state).toBe('pending')
  })

  it('serves a TikTok channel with its shortcuts and its import job', () => {
    const channels = InboxChannelListSchema.parse(call('GET', '/api/v1/inbox/channels').body).items
    const tiktok = channels.find(channel => channel.kind === 'tiktok')
    expect(tiktok).toMatchObject({ phone_number_id: null, connection: { id: 2, provider: 'tiktok', state: 'error' }, needs_reconnect: true })
    expect(InboxTikTokShortcutListSchema.parse(call('GET', '/api/v1/inbox/channels/2/tiktok/shortcuts').body).total).toBe(5)
    const enabled = InboxTikTokShortcutEnableResultSchema.parse(call('POST', '/api/v1/inbox/channels/2/tiktok/shortcuts/enable', { kind: 'prompt', enabled: true }).body)
    expect(enabled.items.every(item => item.kind === 'prompt')).toBe(true)
    expect(InboxTikTokSyncAnswerSchema.parse(call('GET', '/api/v1/inbox/channels/2/tiktok/sync').body).job?.state).toBe('done')
  })

  it('stores the places of the auto-reply board per node, like the server', () => {
    const LAYOUT = '/api/v1/inbox/board/layout'
    const layout = () => InboxBoardLayoutSchema.parse(call('GET', LAYOUT).body)
    expect(layout()).toEqual({ items: [], total: 0 })
    const hours = { key: 'hours', rule_id: null, x: 10, y: 20 }
    const first = { key: null, rule_id: 1, x: -30, y: 200 }
    expect(InboxBoardLayoutSchema.parse(call('PATCH', LAYOUT, { nodes: [hours, first] }).body).total).toBe(2)
    call('PATCH', LAYOUT, { nodes: [{ ...hours, x: 11 }] })
    expect(layout().items).toEqual([{ ...hours, x: 11 }, first])

    expect(call('PATCH', LAYOUT, { nodes: [{ ...first, rule_id: 99 }] })).toMatchObject({ status: 422, body: { field: 'rule_id' } })
    expect(call('PATCH', LAYOUT, { nodes: [{ ...hours, rule_id: 1 }] })).toMatchObject({ status: 422, body: { field: 'nodes' } })
    expect(call('PATCH', LAYOUT, { nodes: [] }).status).toBe(422)
    // A deleted rule takes its place with it.
    call('DELETE', '/api/v1/inbox/rules/1')
    expect(layout().items.map(node => node.key)).toEqual(['hours'])
    expect(call('DELETE', LAYOUT).status).toBe(204)
    expect(layout().total).toBe(0)
  })

  it('filters the list like the server', () => {
    const csat = (query: string) => (call('GET', `/api/v1/inbox/conversations?${query}`).body as { items: { id: number }[] }).items.map(item => item.id)
    expect(csat('csat=good')).toEqual([3])
    expect(csat('csat=bad')).toEqual([])
    const ids = (query: string) => (call('GET', `/api/v1/inbox/conversations?${query}`).body as { items: { id: number }[] }).items.map(item => item.id)
    expect(ids('assignee=me')).toEqual([1])
    expect(ids('assignee=unassigned')).toEqual(expect.arrayContaining([2, 4]))
    expect(ids('state=resolved')).toEqual([3])
    expect(ids('q=فهد')).toEqual([2])
  })

  it('serves conversation counts matching the list totals under the same scope and rejects state/assignee', () => {
    const listTotal = (query: string) => InboxConversationListSchema.parse(call('GET', `/api/v1/inbox/conversations?${query}`).body).total
    for (const scope of ['', 'channel_kind=whatsapp', 'team_id=2', 'unread=true']) {
      const withScope = (extra: string) => (scope ? `${scope}&${extra}` : extra)
      const counts = InboxConversationCountsSchema.parse(call('GET', `/api/v1/inbox/conversations/counts${scope ? `?${scope}` : ''}`).body)
      expect(counts).toEqual({
        open: listTotal(withScope('state=open')),
        pending: listTotal(withScope('state=pending')),
        unassigned: listTotal(withScope('state=open&assignee=unassigned')),
        mine: listTotal(withScope('state=open&assignee=me')),
      })
    }
    expect(call('GET', '/api/v1/inbox/conversations/counts?state=open').status).toBe(422)
    expect(call('GET', '/api/v1/inbox/conversations/counts?assignee=me').status).toBe(422)
  })

  it('refuses free text after the window and accepts an approved template', () => {
    expect(call('POST', '/api/v1/inbox/conversations/2/messages', { body: 'مرحبا' }).status).toBe(422)
    expect(call('POST', '/api/v1/inbox/conversations/2/messages', { template_id: 1, params: ['فهد'] }).status).toBe(422)
    const sent = call('POST', '/api/v1/inbox/conversations/2/messages', { template_id: 1, params: ['فهد', 'الخميس'], button_params: [{ index: 1, value: '4521' }] })
    expect(InboxMessageSchema.parse(sent.body).delivery_state).toBe('queued')
    expect(call('POST', '/api/v1/inbox/conversations/1/messages', { body: 'مرحبا' }).status).toBe(200)
  })

  it('pages messages from the newest, ascending inside a page, like the server', () => {
    const ids = (query: string) => (call('GET', `/api/v1/inbox/conversations/1/messages?${query}`).body as { items: { id: number }[]; total: number })
    const newest = ids('limit=3&offset=0')
    const older = ids('limit=3&offset=3')
    expect(newest.total).toBeGreaterThan(10)
    expect(newest.items).toHaveLength(3)
    expect(older.items).toHaveLength(3)
    expect(older.items[0]!.id).toBeLessThan(newest.items[0]!.id)
  })

  it('shows one message of every kind with its reply, reaction, location and chosen option', () => {
    const items = InboxMessageListSchema.parse(call('GET', '/api/v1/inbox/conversations/1/messages?limit=100').body).items
    expect(new Set(items.map(item => item.kind))).toEqual(new Set(['text', 'image', 'location', 'contacts', 'audio', 'video', 'sticker', 'interactive', 'document', 'flow_response']))
    expect(items.map(item => item.interactive?.type).filter(Boolean)).toEqual(['buttons', 'flow', 'list', 'cta_url'])
    expect(items.some(item => item.reply_to && item.reactions.customer)).toBe(true)
    expect(items.some(item => item.selected_option?.id === 'btn_1')).toBe(true)
  })

  it('uploads a file, sends it once with a caption and a quoted message, and refuses what the server refuses', () => {
    const upload = (name: string, mimetype: string, size: number) => call('POST', '/api/v1/inbox/conversations/1/uploads', { name, mimetype, data: Buffer.alloc(size, 65).toString('base64') })
    expect(upload('big.png', 'image/png', 5 * 1048576 + 1).status).toBe(413)
    expect(upload('big.pdf', 'application/pdf', 10 * 1048576 + 1).status).toBe(413)
    expect(upload('edge.pdf', 'application/pdf', 10 * 1048576).status).toBe(201)
    expect(upload('anim.gif', 'image/gif', 10).status).toBe(422)
    const attachment = InboxAttachmentSchema.parse(upload('plan.pdf', 'application/pdf', 2048).body)
    const target = (call('GET', '/api/v1/inbox/conversations/1/messages?limit=1').body as { items: { id: number }[] }).items[0]!
    const sent = InboxMessageSchema.parse(call('POST', '/api/v1/inbox/conversations/1/messages', { attachment_id: attachment.id, caption: 'الخطة', reply_to_id: target.id }).body)
    expect(sent).toMatchObject({ kind: 'document', body: 'الخطة', attachments: [attachment], reply_to: { id: target.id } })
    expect(call('POST', '/api/v1/inbox/conversations/1/messages', { attachment_id: attachment.id }).status).toBe(422)
    const voice = InboxAttachmentSchema.parse(upload('note.ogg', 'audio/ogg', 2048).body)
    expect(call('POST', '/api/v1/inbox/conversations/1/messages', { attachment_id: voice.id, caption: 'x' }).status).toBe(422)
    expect(InboxMessageSchema.parse(call('POST', '/api/v1/inbox/conversations/1/messages', { attachment_id: voice.id }).body).kind).toBe('audio')
    expect(call('POST', '/api/v1/inbox/conversations/1/messages', { body: 'x', reply_to_id: 99999 }).status).toBe(422)
  })

  it('sends a location and an interactive message only inside the window', () => {
    const location = { latitude: 24.7, longitude: 46.6, name: null, address: null }
    const interactive = { type: 'buttons', body: 'اختر', header: null, footer: null, buttons: [{ id: 'btn_1', title: 'نعم' }] }
    expect(InboxMessageSchema.parse(call('POST', '/api/v1/inbox/conversations/1/messages', { location }).body).location).toEqual(location)
    expect(InboxMessageSchema.parse(call('POST', '/api/v1/inbox/conversations/1/messages', { interactive }).body).interactive).toEqual(interactive)
    expect(call('POST', '/api/v1/inbox/conversations/2/messages', { location }).status).toBe(422)
    expect(call('POST', '/api/v1/inbox/conversations/2/messages', { interactive }).status).toBe(422)
  })

  it('reacts to a message, removes the reaction, and answers typing with 204', () => {
    const target = (call('GET', '/api/v1/inbox/conversations/1/messages?limit=1').body as { items: { id: number }[] }).items[0]!
    expect(InboxMessageSchema.parse(call('POST', `/api/v1/inbox/messages/${target.id}/reaction`, { emoji: '👍' }).body).reactions.agent).toBe('👍')
    expect(InboxMessageSchema.parse(call('POST', `/api/v1/inbox/messages/${target.id}/reaction`, { emoji: '' }).body).reactions.agent).toBeNull()
    expect(call('POST', '/api/v1/inbox/conversations/1/typing').status).toBe(204)
  })

  it('retries only a failed message', () => {
    const failed = (call('GET', '/api/v1/inbox/conversations/2/messages').body as { items: { id: number; delivery_state: string }[] }).items.find(item => item.delivery_state === 'failed')!
    expect(InboxMessageSchema.parse(call('POST', `/api/v1/inbox/messages/${failed.id}/retry`).body).delivery_state).toBe('queued')
    expect(call('POST', `/api/v1/inbox/messages/${failed.id}/retry`).status).toBe(422)
  })

  it('creates a channel of either kind on a connected account of its provider, and refuses any other', () => {
    const whatsapp = InboxChannelSchema.parse(call('POST', '/api/v1/inbox/channels', { name: 'جديدة', kind: 'whatsapp', connection_id: 1, phone_number_id: '12345678' }).body)
    expect(whatsapp).toMatchObject({ kind: 'whatsapp', phone_number_id: '12345678', connection: { id: 1, provider: 'meta', state: 'connected' } })
    const twilio = InboxChannelSchema.parse(call('POST', '/api/v1/inbox/channels', {
      name: 'تويليو', kind: 'whatsapp', connection_id: 3, phone_number_id: '+966500000001',
      meta_connection_id: 1, meta_phone_number_id: '1234567890',
    }).body)
    expect(twilio).toMatchObject({ connection: { provider: 'twilio' }, meta_connection: { provider: 'meta' }, meta_phone_number_id: '1234567890' })
    const detached = InboxChannelSchema.parse(call('PATCH', `/api/v1/inbox/channels/${twilio.id}`, { meta_connection_id: null, meta_phone_number_id: null }).body)
    expect(detached).toMatchObject({ connection: { provider: 'twilio' }, meta_connection: null, meta_phone_number_id: null })
    const tiktok = InboxChannelSchema.parse(call('POST', '/api/v1/inbox/channels', { name: 'تيك توك', kind: 'tiktok', connection_id: 2 }).body)
    expect(tiktok).toMatchObject({ kind: 'tiktok', phone_number_id: null, connection: { id: 2, provider: 'tiktok', state: 'connected' } })
    expect(call('POST', '/api/v1/inbox/channels', { name: 'x', kind: 'whatsapp', connection_id: 2, phone_number_id: '12345678' }).body).toMatchObject({ field: 'connection_id' })
    expect(call('POST', '/api/v1/inbox/channels', { name: 'x', kind: 'whatsapp', connection_id: 1 }).body).toMatchObject({ field: 'phone_number_id' })
    expect(call('POST', '/api/v1/inbox/channels', { name: 'x', kind: 'tiktok', connection_id: 2, phone_number_id: '12345678' }).body).toMatchObject({ field: 'phone_number_id' })
  })

  it('lists the accounts of a kind, with the Meta app id, and refuses an unknown kind', () => {
    const meta = InboxChannelAccountListSchema.parse(call('GET', '/api/v1/inbox/channels/accounts?kind=whatsapp').body)
    expect(meta.items.map(item => [item.id, item.provider, item.app_id])).toEqual([[1, 'meta', '555'], [3, 'twilio', null]])
    const tiktok = InboxChannelAccountListSchema.parse(call('GET', '/api/v1/inbox/channels/accounts?kind=tiktok').body)
    expect(tiktok.items.map(item => [item.id, item.state])).toEqual([[2, 'error']])
    expect(call('GET', '/api/v1/inbox/channels/accounts?kind=sms').status).toBe(422)
  })

  it('patches only the name, the team and the disabled state', () => {
    const patched = InboxChannelSchema.parse(call('PATCH', '/api/v1/inbox/channels/2', { name: 'تيك توك الجديد', team_id: null }).body)
    expect(patched).toMatchObject({ kind: 'tiktok', name: 'تيك توك الجديد', team: null, connection: { id: 2 } })
  })

  it('applies a preset idempotently', () => {
    call('POST', '/api/v1/settings/inbox/presets/clinic')
    const once = (call('GET', '/api/v1/inbox/tags').body as { total: number }).total
    call('POST', '/api/v1/settings/inbox/presets/clinic')
    expect((call('GET', '/api/v1/inbox/tags').body as { total: number }).total).toBe(once)
    expect(call('POST', '/api/v1/settings/inbox/presets/unknown').status).toBe(404)
  })

  it('previews a preset in the contract shape and marks what applying added', () => {
    const before = InboxPresetPreviewSchema.parse(call('GET', '/api/v1/settings/inbox/presets/public_service').body)
    expect(before.applied).toBe(false)
    expect(before.settings).toEqual({ visibility_policy: 'assigned_only', retention_months: 60 })
    expect(before.teams.every(item => !item.exists)).toBe(true)
    call('POST', '/api/v1/settings/inbox/presets/public_service')
    const after = InboxPresetPreviewSchema.parse(call('GET', '/api/v1/settings/inbox/presets/public_service').body)
    expect(after.applied).toBe(true)
    expect([...after.teams, ...after.tags, ...after.canned_replies].every(item => item.exists)).toBe(true)
    expect(InboxPresetPreviewSchema.parse(call('GET', '/api/v1/settings/inbox/presets/clinic').body).settings).toBeNull()
    expect(call('GET', '/api/v1/settings/inbox/presets/unknown').status).toBe(404)
  })

  it('refuses an assignee who is not an agent', () => {
    expect(call('PATCH', '/api/v1/inbox/conversations/4', { revision: 1, assignee_id: 999 }).status).toBe(422)
    expect(InboxConversationDetailSchema.parse(call('PATCH', '/api/v1/inbox/conversations/4', { revision: 1, assignee_id: 5, state: 'pending', tag_ids: [1, 2] }).body).tags).toHaveLength(2)
  })

  it('refuses a patch made from an older revision, like the server', () => {
    const stale = call('PATCH', '/api/v1/inbox/conversations/4', { revision: 7, priority: 'low' })
    expect([stale.status, (stale.body as { code: string }).code]).toEqual([409, 'stale_write'])
    const saved = InboxConversationDetailSchema.parse(call('PATCH', '/api/v1/inbox/conversations/4', { revision: 1, priority: 'low' }).body)
    expect([saved.priority, saved.revision]).toEqual(['low', 2])
  })

  describe('templates', () => {
    const write = (extra: object = {}) => ({
      name: 'new_template', language: 'ar', category: 'utility', allow_category_change: true, header: null, body: 'مرحبا {{1}}', body_examples: ['فهد'], footer: null, buttons: [], ...extra,
    })
    const sendTo = (body: object) => call('POST', '/api/v1/inbox/conversations/2/messages', body)

    it('serves every template in the contract shape and filters by status, category and name', () => {
      const ids = (query: string) => InboxTemplateListSchema.parse(call('GET', `/api/v1/inbox/channels/1/templates?${query}`).body).items.map(item => item.id)
      expect(ids('')).toEqual([1, 2, 3, 4, 5, 6, 7, 8])
      expect(ids('status=approved')).toEqual([1, 2, 4, 6, 7, 8])
      expect(ids('status=rejected')).toEqual([3])
      expect(ids('category=authentication')).toEqual([4])
      expect(ids('q=follow')).toEqual([2])
      expect(InboxTemplateSchema.parse(call('GET', '/api/v1/inbox/templates/3').body).status_reason).toContain('Meta')
      expect(call('GET', '/api/v1/inbox/templates/99').status).toBe(404)
    })

    it('creates a pending template, refuses a duplicate or a Meta rejection with the message and field', () => {
      const created = call('POST', '/api/v1/inbox/channels/1/templates', write())
      expect(created.status).toBe(201)
      expect(InboxTemplateSchema.parse(created.body)).toMatchObject({ status: 'pending', param_count: 1, editable: false })
      expect(call('POST', '/api/v1/inbox/channels/1/templates', write()).body).toMatchObject({ code: 'invalid', field: 'name' })
      expect(call('POST', '/api/v1/inbox/channels/1/templates', write({ name: 'other', body: 'forbidden {{1}}' })).body).toMatchObject({ field: 'body' })
    })

    it('stores Meta\'s fixed text for an authentication template', () => {
      const auth = call('POST', '/api/v1/inbox/channels/1/templates', { name: 'otp', language: 'ar', category: 'authentication', add_security_recommendation: false, code_expiration_minutes: 5, otp_button_text: 'نسخ' })
      expect(InboxTemplateSchema.parse(auth.body)).toMatchObject({ category: 'authentication', param_count: 1, buttons: [], otp_button_text: 'نسخ', footer: expect.stringContaining('5') })
    })

    it('needs the app id and a sample file for a media header', () => {
      const sample = call('POST', '/api/v1/inbox/channels/1/templates/uploads', { name: 'a.png', mimetype: 'image/png', data: 'aGVsbG8=' })
      expect(sample.status).toBe(201)
      const header = { type: 'image', example_attachment_id: (sample.body as { id: number }).id }
      expect(InboxTemplateSchema.parse(call('POST', '/api/v1/inbox/channels/1/templates', write({ header })).body).header).toMatchObject({ type: 'image' })
      expect(call('POST', '/api/v1/inbox/channels/1/templates', write({ name: 'x2', header: { type: 'image', example_attachment_id: 999 } })).body).toMatchObject({ field: 'header' })
      setInboxConnectionAppId(1, null)
      expect(call('POST', '/api/v1/inbox/channels/1/templates', write({ name: 'x3', header })).body).toMatchObject({ field: 'app_id' })
    })

    it('flags a template LiwanOS cannot fill, and refuses to edit or send it', () => {
      const items = InboxTemplateListSchema.parse(call('GET', '/api/v1/inbox/channels/1/templates').body).items
      expect(items.filter(item => !item.supported).map(item => item.id)).toEqual([6])
      expect(call('PATCH', '/api/v1/inbox/templates/6', write({ name: 'named_greeting' })).status).toBe(422)
      expect(sendTo({ template_id: 6, params: [] }).status).toBe(422)
    })

    it('edits an editable template, refuses a rename and a locked template, and deletes', () => {
      expect(InboxTemplateSchema.parse(call('PATCH', '/api/v1/inbox/templates/3', write({ name: 'summer_offer', body: 'جديد' , body_examples: [] })).body).status).toBe('pending')
      expect(call('PATCH', '/api/v1/inbox/templates/2', write({ name: 'renamed' })).body).toMatchObject({ field: 'name' })
      expect(call('PATCH', '/api/v1/inbox/templates/5', write({ name: 'weekly_digest' })).status).toBe(422)
      expect(call('DELETE', '/api/v1/inbox/templates/2').status).toBe(204)
      expect(call('GET', '/api/v1/inbox/templates/2').status).toBe(404)
    })

    it('sends only an approved template with its header and button values', () => {
      expect(sendTo({ template_id: 5, params: ['1'] }).status).toBe(422)
      expect(sendTo({ template_id: 1, params: ['فهد', 'الخميس'] }).body).toMatchObject({ field: 'button_params' })
      const reminder = InboxMessageSchema.parse(sendTo({ template_id: 1, params: ['فهد', 'الخميس'], button_params: [{ index: 1, value: '4521' }] }).body)
      expect(reminder.template).toMatchObject({ name: 'appointment_reminder', header_text: 'تذكير بموعدك', footer: 'عيادة الأمل', buttons: [{ type: 'quick_reply' }, { type: 'url' }] })
      expect(sendTo({ template_id: 2, params: [] }).body).toMatchObject({ field: 'header_attachment_id' })
      const file = call('POST', '/api/v1/inbox/conversations/2/uploads', { name: 'a.png', mimetype: 'image/png', data: 'aGVsbG8=' }).body as { id: number }
      const withImage = InboxMessageSchema.parse(sendTo({ template_id: 2, params: [], header_attachment_id: file.id }).body)
      expect(withImage.attachments).toHaveLength(1)
      expect(sendTo({ template_id: 4, params: ['918273'] }).status).toBe(200)
    })
  })

  describe('automation', () => {
    const rule = (extra: object = {}) => ({
      channel_id: null, name: 'استفسار الأسعار', active: true, match_kind: 'contains', keywords: ['سعر'], option_id: null,
      flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true,
      reply: { body: 'الأسعار في القائمة.' }, resolve: false, team_id: null, assignee_id: null, tag_ids: [], priority: null, ...extra,
    })
    const test = (body: object) => InboxRuleTestResultSchema.parse(call('POST', '/api/v1/inbox/rules/test', { channel_id: 1, text: null, option_id: null, flow_id: null, at: null, ...body }).body)

    it('creates and updates team assignment policies and rejects unknown values', () => {
      const listed = InboxTeamListSchema.parse(call('GET', '/api/v1/inbox/teams').body)
      expect(listed.items.every(team => team.assignment_policy === null)).toBe(true)
      const created = InboxTeamSchema.parse(call('POST', '/api/v1/inbox/teams', { name: 'الدعم', member_ids: [5], assignment_policy: 'round_robin' }).body)
      expect(created.assignment_policy).toBe('round_robin')
      const patched = InboxTeamSchema.parse(call('PATCH', `/api/v1/inbox/teams/${created.id}`, { assignment_policy: 'least_open' }).body)
      expect(patched.assignment_policy).toBe('least_open')
      const inherited = InboxTeamSchema.parse(call('PATCH', `/api/v1/inbox/teams/${created.id}`, { assignment_policy: null }).body)
      expect(inherited.assignment_policy).toBeNull()
      expect(call('POST', '/api/v1/inbox/teams', { name: 'ناقص', member_ids: [] })).toMatchObject({ status: 422, body: { code: 'invalid', field: 'assignment_policy' } })
      expect(call('POST', '/api/v1/inbox/teams', { name: 'خطأ', member_ids: [], assignment_policy: 'random' })).toMatchObject({ status: 422, body: { field: 'assignment_policy' } })
      expect(call('PATCH', `/api/v1/inbox/teams/${created.id}`, { assignment_policy: 'random' })).toMatchObject({ status: 422, body: { field: 'assignment_policy' } })
    })

    it('serves agent availability and shifts in the contract shape', () => {
      expect(InboxSettingsSchema.parse(call('GET', '/api/v1/settings/inbox').body)).toMatchObject({ agent_shifts_enabled: false, unavailable_release: 'keep' })
      expect(InboxAgentListSchema.parse(call('GET', '/api/v1/inbox/agents').body).items.every(agent => agent.effective_available)).toBe(true)
      expect(InboxAgentSchema.parse(call('PATCH', '/api/v1/inbox/agents/5', { available: false }).body)).toMatchObject({ id: 5, available: false, effective_available: false })
      expect(InboxAgentShiftsSchema.parse(call('PUT', '/api/v1/inbox/agents/5/shifts', { ranges: [{ weekday: 0, from: '08:00', to: '16:00' }] }).body).ranges).toHaveLength(1)
      expect(InboxAgentShiftsSchema.parse(call('GET', '/api/v1/inbox/agents/5/shifts').body).ranges).toHaveLength(1)
      expect(InboxAgentSchema.parse(call('GET', '/api/v1/inbox/agents/5').body).id).toBe(5)
      expect(call('GET', '/api/v1/inbox/agents/999').status).toBe(404)
      expect(call('PATCH', '/api/v1/inbox/agents/5', {}).status).toBe(422)
    })

    it('serves the four routes of the bridge to HR in the contract shape', () => {
      const source = (id: number) => InboxAgentShiftSourceSchema.parse(call('GET', `/api/v1/inbox/agents/${id}/shift-source`).body)
      expect(source(5)).toEqual({ managed_by: 'inbox', week: [], request: null, can_request: false })
      expect(source(6).week).toHaveLength(7)
      expect(InboxShiftOwnershipSchema.parse(call('GET', '/api/v1/inbox/hr/shift-ownership').body).managed_by_hr).toBe(1)
      expect(call('POST', '/api/v1/inbox/agents/5/shift-requests', { date_start: '2026-11-08', note: 'x' })).toMatchObject({ status: 422, body: { code: 'agent_not_employee' } })
      const raised = InboxShiftRequestSchema.parse(call('POST', '/api/v1/inbox/agents/6/shift-requests', { date_start: '2026-11-08', note: 'Mornings' }).body)
      expect(source(6).request).toEqual(raised)
      expect(call('POST', '/api/v1/inbox/agents/6/shift-requests', { date_start: '2026-11-09', note: 'x' })).toMatchObject({ status: 409, body: { code: 'shift_request_pending' } })
      const withdrawn = InboxShiftRequestSchema.parse(call('POST', `/api/v1/inbox/agents/6/shift-requests/${raised.id}/withdraw`).body)
      expect(withdrawn).toMatchObject({ state: 'withdrawn', can_withdraw: false })
      expect(call('PUT', '/api/v1/inbox/agents/6/shifts', { ranges: [] })).toMatchObject({ status: 409, body: { code: 'shifts_managed_by_hr' } })
    })

    it('serves the settings, hours, automatic messages and rules in the contract shape', () => {
      expect(InboxSettingsSchema.parse(call('GET', '/api/v1/settings/inbox').body)).toMatchObject({ assignment_policy: 'manual', first_response_alert_minutes: 0 })
      expect(InboxWorkingHoursSchema.parse(call('GET', '/api/v1/inbox/working-hours').body).days.length).toBeGreaterThan(0)
      expect(InboxTeamWorkingHoursSchema.parse(call('GET', '/api/v1/inbox/teams/1/working-hours').body).working_hours).toBeNull()
      expect(InboxChannelAutomationSchema.parse(call('GET', '/api/v1/inbox/channels/1/automation').body).welcome.enabled).toBe(true)
      expect(InboxAutomationChannelListSchema.parse(call('GET', '/api/v1/inbox/automation/channels').body)).toEqual({ items: [{ id: 1, company_id: 1, name: 'واتساب الاستقبال', kind: 'whatsapp', state: 'connected' }, { id: 2, company_id: 1, name: 'تيك توك العيادة', kind: 'tiktok', state: 'error' }], total: 2 })
      expect(call('POST', '/api/v1/inbox/rules/test', { channel_id: 1, text: 'x' }).status).toBe(422)
      expect(InboxRuleListSchema.parse(call('GET', '/api/v1/inbox/rules').body).total).toBe(2)
      const messages = InboxMessageListSchema.parse(call('GET', '/api/v1/inbox/conversations/1/messages?limit=100').body).items
      expect(messages.some(item => item.automated)).toBe(true)
      expect(messages.some(item => item.direction === 'note' && item.author === null && !item.automated)).toBe(true)
      expect(InboxConversationDetailSchema.parse(call('GET', '/api/v1/inbox/conversations/3').body).csat).toMatchObject({ score: 'good' })
    })

    it('saves hours, refuses a backwards range, and gives a team its own hours or none', () => {
      const hours = { timezone: 'Asia/Dubai', days: [{ weekday: 1, from: '08:00', to: '12:00' }], holidays: [] }
      expect(InboxWorkingHoursSchema.parse(call('PUT', '/api/v1/inbox/working-hours', hours).body)).toEqual(hours)
      expect(call('PUT', '/api/v1/inbox/working-hours', { ...hours, days: [{ weekday: 1, from: '12:00', to: '08:00' }] })).toMatchObject({ status: 422, body: { code: 'invalid', field: 'days' } })
      expect(InboxTeamWorkingHoursSchema.parse(call('PUT', '/api/v1/inbox/teams/2/working-hours', { working_hours: hours }).body).working_hours).toEqual(hours)
      expect(InboxTeamWorkingHoursSchema.parse(call('PUT', '/api/v1/inbox/teams/2/working-hours', { working_hours: null }).body).working_hours).toBeNull()
      expect(call('GET', '/api/v1/inbox/teams/99/working-hours').status).toBe(404)
    })

    it('refuses an enabled automatic message without content and a policy it does not know', () => {
      expect(call('PATCH', '/api/v1/inbox/channels/1/automation', { away: { enabled: true, repeat_hours: 12, content: null } })).toMatchObject({ status: 422, body: { field: 'away.content' } })
      const away = { enabled: true, repeat_hours: 6, content: { body: 'خارج الدوام' } }
      expect(InboxChannelAutomationSchema.parse(call('PATCH', '/api/v1/inbox/channels/1/automation', { away }).body).away).toEqual(away)
      expect(call('PATCH', '/api/v1/settings/inbox', { assignment_policy: 'random' }).status).toBe(422)
      expect(InboxSettingsSchema.parse(call('PATCH', '/api/v1/settings/inbox', { assignment_policy: 'round_robin', first_response_alert_minutes: 15 }).body).assignment_policy).toBe('round_robin')
    })

    it('creates, edits, reorders and deletes rules, refusing a rule without keywords or action', () => {
      const created = call('POST', '/api/v1/inbox/rules', rule())
      expect(created.status).toBe(201)
      const id = InboxRuleSchema.parse(created.body).id
      expect(call('POST', '/api/v1/inbox/rules', rule({ keywords: [] }))).toMatchObject({ status: 422, body: { field: 'keywords' } })
      expect(call('POST', '/api/v1/inbox/rules', rule({ reply: null }))).toMatchObject({ status: 422, body: { field: 'reply' } })
      expect(InboxRuleSchema.parse(call('PATCH', `/api/v1/inbox/rules/${id}`, { active: false }).body)).toMatchObject({ active: false, name: 'استفسار الأسعار' })
      expect(InboxRuleListSchema.parse(call('POST', '/api/v1/inbox/rules/reorder', { ids: [id, 1, 2] }).body).items.map(item => item.id)).toEqual([id, 1, 2])
      expect(InboxRuleListSchema.parse(call('GET', '/api/v1/inbox/rules').body).items.map(item => item.id)).toEqual([id, 1, 2])
      expect(call('POST', '/api/v1/inbox/rules/reorder', { ids: [1] }).status).toBe(422)
      expect(call('DELETE', `/api/v1/inbox/rules/${id}`).status).toBe(204)
      expect(call('GET', `/api/v1/inbox/rules/${id}`).status).toBe(404)
    })

    it('dry-runs the rules: words ignore diacritics, a stop ends the search, an inactive rule never fires', () => {
      expect(test({ text: 'أريد حَجْز موعد' }).rules.map(item => item.id)).toEqual([1])
      expect(test({ text: 'شكوى من التأخير' }).rules.map(item => item.id)).toEqual([2])
      call('PATCH', '/api/v1/inbox/rules/2', { stop: false, active: true })
      call('POST', '/api/v1/inbox/rules', rule({ match_kind: 'any', keywords: [], name: 'كل شيء' }))
      expect(test({ text: 'شكوى' }).rules.map(item => item.name)).toEqual(['شكوى عاجلة', 'كل شيء'])
      call('PATCH', '/api/v1/inbox/rules/1', { active: false })
      expect(test({ text: 'حجز' }).rules.map(item => item.name)).toEqual(['كل شيء'])
      expect(call('POST', '/api/v1/inbox/rules/test', { channel_id: 9, text: 'x', option_id: null, flow_id: null, at: null }).status).toBe(422)
    })

    it('answers the welcome inside hours and the away message outside them', () => {
      const monday10 = '2026-10-26T07:00:00Z'
      const monday22 = '2026-10-26T19:00:00Z'
      expect(test({ at: monday10 })).toMatchObject({ inside_hours: true, auto_message: 'welcome' })
      call('PATCH', '/api/v1/inbox/channels/1/automation', { away: { enabled: true, repeat_hours: 12, content: { body: 'خارج الدوام' } } })
      expect(test({ at: monday22 })).toMatchObject({ inside_hours: false, auto_message: 'away' })
      expect(test({ at: '2026-09-23T07:00:00Z' }).inside_hours).toBe(false)
    })
  })
  describe('forms', () => {
    const screen = (fields: object[], extra: object = {}) => ({ title: 'بياناتك', footer_label: 'إرسال', fields, ...extra })
    const nameField = { kind: 'text_input', key: 'full_name', label: 'الاسم', required: true, sensitive: false, input_type: 'text', helper_text: null, min_chars: null, max_chars: null }
    const write = (extra: object = {}) => ({ name: 'نموذج جديد', category: 'lead_generation', language: 'ar', completion_message: null, screens: [screen([nameField])], ...extra })
    const flowsOf = (query = '') => InboxFlowListSchema.parse(call('GET', `/api/v1/inbox/channels/1/flows${query}`).body)

    it('serves a published, a draft and an external form in the contract shape, filtered like the server', () => {
      expect(flowsOf().items.map(item => [item.id, item.status, item.supported])).toEqual([[1, 'published', true], [2, 'draft', true], [3, 'published', false]])
      expect(flowsOf('?status=draft').items.map(item => item.id)).toEqual([2])
      expect(flowsOf('?sendable=true').items.map(item => item.id)).toEqual([1, 3])
      expect(flowsOf('?q=موعد').items.map(item => item.id)).toEqual([1])
      expect(InboxFlowSchema.parse(call('GET', '/api/v1/inbox/flows/1').body)).toMatchObject({ submission_count: 1, screens: [{ key: 'SCREEN_A' }, { key: 'SCREEN_B' }] })
      expect(call('GET', '/api/v1/inbox/flows/99').status).toBe(404)
    })

    it('creates a draft, refuses a duplicate name and an invalid form, and puts Meta\'s errors on the field', () => {
      const created = call('POST', '/api/v1/inbox/channels/1/flows', write())
      expect(created.status).toBe(201)
      expect(InboxFlowSchema.parse(created.body)).toMatchObject({ status: 'draft', editable: true, validation_errors: [] })
      expect(call('POST', '/api/v1/inbox/channels/1/flows', write()).body).toMatchObject({ field: 'name' })
      expect(call('POST', '/api/v1/inbox/channels/1/flows', write({ name: 'x', screens: [screen([{ kind: 'heading', text: 'فقط' }])] })).status).toBe(422)
      const rejected = InboxFlowSchema.parse(call('POST', '/api/v1/inbox/channels/1/flows', write({ name: 'y', screens: [screen([{ ...nameField, label: 'forbidden' }])] })).body)
      expect(rejected.validation_errors).toEqual([expect.objectContaining({ path: '$.screens[0].layout.children[0]' })])
      expect(call('POST', `/api/v1/inbox/flows/${rejected.id}/publish`).status).toBe(422)
    })

    it('replaces a draft, refuses to edit a published form, publishes, deprecates and deletes only what the status allows', () => {
      expect(InboxFlowSchema.parse(call('PATCH', '/api/v1/inbox/flows/2', write({ name: 'استفسار عن طلب' })).body).screens).toHaveLength(1)
      expect(call('PATCH', '/api/v1/inbox/flows/1', write({ name: 'طلب موعد' })).status).toBe(422)
      expect(call('DELETE', '/api/v1/inbox/flows/1').status).toBe(422)
      expect(InboxFlowSchema.parse(call('POST', '/api/v1/inbox/flows/2/publish').body)).toMatchObject({ status: 'published', sendable: true, editable: false })
      expect(call('POST', '/api/v1/inbox/flows/2/publish').status).toBe(422)
      expect(InboxFlowSchema.parse(call('POST', '/api/v1/inbox/flows/2/deprecate').body)).toMatchObject({ status: 'deprecated', sendable: false })
      const draft = InboxFlowSchema.parse(call('POST', '/api/v1/inbox/channels/1/flows', write({ name: 'مؤقت' })).body)
      expect(call('DELETE', `/api/v1/inbox/flows/${draft.id}`).status).toBe(204)
    })

    it('copies a form into a draft and, when published with replace, takes over its rules and deprecates it', () => {
      call('POST', '/api/v1/inbox/rules', { channel_id: 1, name: 'عند الطلب', active: true, match_kind: 'flow', keywords: [], option_id: null, flow_id: 1, hours: 'any', stop: true, reply: { body: 'شكرًا' }, resolve: false, team_id: null, assignee_id: null, tag_ids: [], priority: null })
      const copy = InboxFlowSchema.parse(call('POST', '/api/v1/inbox/flows/1/copy', { name: 'طلب موعد 2', replace: true }).body)
      expect(copy).toMatchObject({ status: 'draft', replaces: { id: 1 }, screens: [{ key: 'SCREEN_A' }, { key: 'SCREEN_B' }] })
      expect(call('POST', '/api/v1/inbox/flows/1/copy', { name: 'طلب موعد 2', replace: false }).body).toMatchObject({ field: 'name' })
      expect(call('POST', '/api/v1/inbox/flows/3/copy', { name: 'x', replace: false }).status).toBe(422)
      call('POST', `/api/v1/inbox/flows/${copy.id}/publish`)
      expect(InboxFlowSchema.parse(call('GET', '/api/v1/inbox/flows/1').body).status).toBe('deprecated')
      expect(InboxRuleListSchema.parse(call('GET', '/api/v1/inbox/rules').body).items.find(item => item.match_kind === 'flow')?.flow).toEqual({ id: copy.id, name: 'طلب موعد 2' })
    })

    it('answers the Meta preview link and the sync', () => {
      expect(InboxFlowPreviewSchema.parse(call('GET', '/api/v1/inbox/flows/1/preview').body).url).toMatch(/^https:/)
      expect(InboxFlowListSchema.parse(call('POST', '/api/v1/inbox/channels/1/flows/sync').body).total).toBe(3)
    })

    it('sends a sendable form of the conversation\'s channel only, and turns the customer\'s answer into a submission and a card', () => {
      const send = (flow_id: number) => call('POST', '/api/v1/inbox/conversations/1/messages', { interactive: { type: 'flow', body: 'املأ النموذج', header: null, footer: null, flow_id, cta: 'افتح' } })
      expect(send(2).status).toBe(422)
      expect(send(99).status).toBe(422)
      expect(InboxMessageSchema.parse(send(1).body).interactive).toMatchObject({ type: 'flow', flow_id: 1 })
      const answered = InboxMessageSchema.parse(call('POST', '/api/v1/inbox/__mock/flow-answer', { conversation_id: 1, flow_id: 1 }).body)
      expect(answered).toMatchObject({ kind: 'flow_response', direction: 'in', flow_response: { flow: { id: 1 }, conversation_id: 1 } })
      const submissions = InboxFlowSubmissionListSchema.parse(call('GET', '/api/v1/inbox/flows/1/submissions').body)
      expect(submissions.total).toBe(2)
      expect(submissions.items[0]!.id).toBe(answered.flow_response!.id)
      expect(InboxFlowSubmissionListSchema.parse(call('GET', '/api/v1/inbox/flows/1/submissions?date_from=2999-01-01').body).total).toBe(0)
      expect(InboxFlowSubmissionListSchema.parse(call('GET', '/api/v1/inbox/conversations/1/flow-submissions').body).total).toBe(2)
      expect(InboxFlowSubmissionListSchema.parse(call('GET', '/api/v1/inbox/conversations/2/flow-submissions').body).total).toBe(0)
    })

    it('reads a template flow button back with its form, and dry-runs a form rule', () => {
      const template = InboxTemplateSchema.parse(call('GET', '/api/v1/inbox/templates/7').body)
      expect(template.buttons).toEqual([{ type: 'flow', text: 'احجز موعدًا', flow: { id: 1, name: 'طلب موعد' }, provider_flow_id: '4401234567890' }])
      const created = InboxTemplateSchema.parse(call('POST', '/api/v1/inbox/channels/1/templates', {
        name: 'flow_template', language: 'ar', category: 'utility', allow_category_change: true, header: null, body: 'اضغط', body_examples: [], footer: null, buttons: [{ type: 'flow', text: 'افتح', flow_id: 1 }],
      }).body)
      expect(created.buttons[0]).toMatchObject({ type: 'flow', flow: { id: 1 } })
      const baseFlowRule = {
        channel_id: 1, name: 'عند الطلب', active: true, match_kind: 'flow', keywords: [], option_id: null, flow_id: 1,
        flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true, reply: null, resolve: false, team_id: null, assignee_id: null, tag_ids: [], priority: 'high',
      }
      call('POST', '/api/v1/inbox/rules', baseFlowRule)
      const run = (flow_id: number | null, flow_answers?: Record<string, string | string[] | boolean> | null) =>
        InboxRuleTestResultSchema.parse(call('POST', '/api/v1/inbox/rules/test', { channel_id: 1, text: null, option_id: null, flow_id, ...(flow_answers !== undefined ? { flow_answers } : {}), at: null }).body)
      expect(run(1).rules.map(item => item.name)).toEqual(['عند الطلب'])
      expect(run(2).rules).toEqual([])
      expect(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'بلا نموذج', flow_id: null }).body).toMatchObject({ field: 'flow_id' })

      // Flow field condition validation and matching
      expect(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'ناقص', flow_field_key: 'service', flow_answer_value: null })).toMatchObject({ status: 422, body: { field: 'flow_answer_value' } })
      expect(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'بلا حقل', flow_field_key: null, flow_answer_value: 'o1' })).toMatchObject({ status: 422, body: { field: 'flow_field_key' } })
      expect(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'حقل مجهول', flow_field_key: 'unknown_field', flow_answer_value: 'o1' })).toMatchObject({ status: 422, body: { field: 'flow_field_key' } })
      expect(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'خيار مجهول', flow_field_key: 'service', flow_answer_value: 'o99' })).toMatchObject({ status: 422, body: { field: 'flow_answer_value' } })
      expect(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'موافقة خاطئة', flow_field_key: 'consent', flow_answer_value: 'yes' })).toMatchObject({ status: 422, body: { field: 'flow_answer_value' } })
      expect(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'تاريخ خاطئ', flow_field_key: 'preferred_date', flow_answer_value: 'tomorrow' })).toMatchObject({ status: 422, body: { field: 'flow_answer_value' } })

      const serviceRule = InboxRuleSchema.parse(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'توجيه الكشف', flow_field_key: 'service', flow_answer_value: 'o1', stop: false }).body)
      const consentRule = InboxRuleSchema.parse(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'عميل موافق', flow_field_key: 'consent', flow_answer_value: 'true', stop: false }).body)
      const nameRule = InboxRuleSchema.parse(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'أحمد', flow_field_key: 'full_name', flow_answer_value: 'احمد', stop: false }).body)
      const dateRule = InboxRuleSchema.parse(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'تاريخ محدد', flow_field_key: 'preferred_date', flow_answer_value: '2026-11-05', stop: false }).body)
      expect([serviceRule.flow_field_key, serviceRule.flow_answer_value]).toEqual(['service', 'o1'])
      // Put the specific rules before the unconditional rule
      const allIds = InboxRuleListSchema.parse(call('GET', '/api/v1/inbox/rules').body).items.map(item => item.id)
      const specific = [serviceRule.id, consentRule.id, nameRule.id, dateRule.id]
      call('POST', '/api/v1/inbox/rules/reorder', { ids: [...specific, ...allIds.filter(id => !specific.includes(id))] })

      expect(run(1, { service: 'o1', consent: true, full_name: 'أَحْمَد', preferred_date: '2026-11-05' }).rules.map(item => item.name))
        .toEqual(['توجيه الكشف', 'عميل موافق', 'أحمد', 'تاريخ محدد', 'عند الطلب'])
      expect(run(1, { service: 'o2', consent: false }).rules.map(item => item.name)).toEqual(['عند الطلب'])
      expect(run(1).rules.map(item => item.name)).toEqual(['عند الطلب'])
    })

    it('blocks draft edits and replacement publishes that break a flow answer rule without mutating state', () => {
      const baseFlowRule = {
        channel_id: 1, active: true, match_kind: 'flow', keywords: [], option_id: null,
        hours: 'any', stop: true, reply: null, resolve: false, team_id: null, assignee_id: null, tag_ids: [], priority: 'high',
      }
      // Draft flow 2 has checkbox `topics` with option `o1`; rule depends on it
      expect(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'موضوع الطلب', flow_id: 2, flow_field_key: 'topics', flow_answer_value: 'o1' }).status).toBe(201)
      const draftBlocked = call('PATCH', '/api/v1/inbox/flows/2', write({ name: 'استفسار عن طلب' }))
      expect(draftBlocked).toMatchObject({ status: 422, body: { code: 'invalid' } })
      expect(InboxFlowSchema.parse(call('GET', '/api/v1/inbox/flows/2').body).screens[0]!.fields.some(field => 'key' in field && field.key === 'topics')).toBe(true)

      // Published flow 1 has dropdown `service` with option `o1`; copy with replace: true then drop `service`
      const ruleOnOriginal = InboxRuleSchema.parse(call('POST', '/api/v1/inbox/rules', { ...baseFlowRule, name: 'توجيه الكشف', flow_id: 1, flow_field_key: 'service', flow_answer_value: 'o1' }).body)
      const copy = InboxFlowSchema.parse(call('POST', '/api/v1/inbox/flows/1/copy', { name: 'طلب موعد معدل', replace: true }).body)
      expect(call('PATCH', `/api/v1/inbox/flows/${copy.id}`, write({ name: 'طلب موعد معدل' })).status).toBe(200)
      const publishBlocked = call('POST', `/api/v1/inbox/flows/${copy.id}/publish`)
      expect(publishBlocked).toMatchObject({ status: 422, body: { code: 'invalid', field: 'replace' } })
      expect(InboxFlowSchema.parse(call('GET', `/api/v1/inbox/flows/${copy.id}`).body).status).toBe('draft')
      expect(InboxFlowSchema.parse(call('GET', '/api/v1/inbox/flows/1').body).status).toBe('published')
      expect(InboxRuleSchema.parse(call('GET', `/api/v1/inbox/rules/${ruleOnOriginal.id}`).body).flow).toEqual({ id: 1, name: 'طلب موعد' })
    })
  })

  describe('number health and business profile', () => {
    const channel = () => InboxChannelSchema.parse(call('GET', '/api/v1/inbox/channels/1').body)

    it('gives every channel a health block, a new one an empty block, and the test fills and stamps it', () => {
      expect(channel().health).toMatchObject({ quality_rating: 'green', messaging_limit: 'tier_2k', account_state: 'active', template_insights_enabled: false })
      const created = InboxChannelSchema.parse(call('POST', '/api/v1/inbox/channels', { name: 'جديدة', kind: 'whatsapp', connection_id: 1, phone_number_id: '12345678' }).body)
      expect(created.health).toMatchObject({ quality_rating: 'unknown', checked_at: null, display_phone_number: null })
      const tested = InboxChannelSchema.parse(call('POST', `/api/v1/inbox/channels/${created.id}/test`).body)
      expect(tested.health.checked_at).not.toBeNull()
    })

    it('lists the alert timeline newest first and pages it', () => {
      const alerts = InboxChannelAlertListSchema.parse(call('GET', '/api/v1/inbox/channels/1/alerts').body)
      expect(alerts.total).toBe(3)
      expect(alerts.items.map(item => item.kind)).toEqual(['name_rejected', 'quality_changed', 'messaging_limit_changed'])
      expect(InboxChannelAlertListSchema.parse(call('GET', '/api/v1/inbox/channels/1/alerts?limit=1&offset=1').body).items.map(item => item.id)).toEqual([2])
    })

    it('requests a display name, which waits for review and writes a timeline row', () => {
      expect(call('POST', '/api/v1/inbox/channels/1/display-name', { name: 'ab' }).status).toBe(422)
      expect(InboxChannelSchema.parse(call('POST', '/api/v1/inbox/channels/1/display-name', { name: 'عيادة الأمل الجديدة' }).body).health).toMatchObject({ name_status: 'pending_review', requested_name: 'عيادة الأمل الجديدة' })
      expect(InboxChannelAlertListSchema.parse(call('GET', '/api/v1/inbox/channels/1/alerts').body).items[0]).toMatchObject({ kind: 'name_pending', severity: 'info' })
    })

    it('takes a six-digit PIN once and answers without a body; the PIN is never echoed', () => {
      expect(call('POST', '/api/v1/inbox/channels/1/two-step-pin', { pin: '12345' }).status).toBe(422)
      const done = call('POST', '/api/v1/inbox/channels/1/two-step-pin', { pin: '482910' })
      expect(done.status).toBe(204)
      expect(JSON.stringify(done)).not.toContain('482910')
      expect(call('POST', '/api/v1/inbox/channels/1/register', { pin: 'abcdef' }).status).toBe(422)
      expect(JSON.stringify(call('POST', '/api/v1/inbox/channels/1/register', { pin: '482910' }).body)).not.toContain('482910')
    })

    it('enables template insights once and syncs analytics', () => {
      expect(InboxChannelSchema.parse(call('POST', '/api/v1/inbox/channels/1/template-insights', {}).body).health.template_insights_enabled).toBe(true)
      expect(InboxChannelSchema.parse(call('POST', '/api/v1/inbox/channels/1/analytics/sync', {}).body).health.analytics_error).toBeNull()
    })

    it('reads and patches the profile with Meta\'s limits, and needs the app id for a picture', () => {
      expect(InboxBusinessProfileSchema.parse(call('GET', '/api/v1/inbox/channels/1/profile').body).websites).toHaveLength(1)
      expect(call('PATCH', '/api/v1/inbox/channels/1/profile', { about: '' }).body).toMatchObject({ field: 'about' })
      expect(call('PATCH', '/api/v1/inbox/channels/1/profile', { about: 'x'.repeat(140) }).status).toBe(422)
      expect(call('PATCH', '/api/v1/inbox/channels/1/profile', { websites: ['ftp://x.test'] }).body).toMatchObject({ field: 'websites' })
      const patched = InboxBusinessProfileSchema.parse(call('PATCH', '/api/v1/inbox/channels/1/profile', { about: 'نبذة جديدة', address: '', vertical: 'retail' }).body)
      expect(patched).toMatchObject({ about: 'نبذة جديدة', address: null, vertical: 'retail' })
      const picture = { name: 'a.png', mimetype: 'image/png', data: 'aGVsbG8=' }
      expect(InboxBusinessProfileSchema.parse(call('PUT', '/api/v1/inbox/channels/1/profile/picture', picture).body).picture_url).not.toBeNull()
      expect(call('PUT', '/api/v1/inbox/channels/1/profile/picture', { ...picture, mimetype: 'image/gif' }).status).toBe(422)
      setInboxConnectionAppId(1, null)
      expect(call('PUT', '/api/v1/inbox/channels/1/profile/picture', picture).body).toMatchObject({ field: 'app_id' })
    })
  })

  describe('reports', () => {
    const RANGE = 'from=2026-10-01&to=2026-10-30'

    it('serves paginated minimal report filter references without a date or billing query', () => {
      const channels = InboxRefListSchema.parse(call('GET', '/api/v1/inbox/reports/options?by=channel').body)
      expect(channels.items.map(item => item.id)).toEqual([1, 2])
      const whatsapp = InboxRefListSchema.parse(call('GET', '/api/v1/inbox/reports/options?by=channel&kind=whatsapp').body)
      expect(whatsapp.items.map(item => item.id)).toEqual([1])
      for (const by of ['team', 'agent']) {
        expect(InboxRefListSchema.parse(call('GET', `/api/v1/inbox/reports/options?by=${by}&limit=1`).body).items).toHaveLength(1)
      }
    })

    it('serves an overview that is contract-valid, with the previous period, a daily series and consistent buckets', () => {
      const overview = InboxReportOverviewSchema.parse(call('GET', `/api/v1/inbox/reports/overview?${RANGE}`).body)
      expect(overview).toMatchObject({ granularity: 'day', timezone: 'Asia/Riyadh' })
      expect(overview.series).toHaveLength(30)
      const buckets = overview.totals.first_response.buckets
      expect(Object.values(buckets).reduce((a, b) => a + b, 0)).toBe(overview.totals.first_response.count)
      expect(overview.series.reduce((sum, point) => sum + point.messages_in, 0)).toBe(overview.totals.messages_in)
      expect(overview.previous.messages_in).toBeGreaterThan(0)
    })

    it('switches the granularity at 62 and 190 days and refuses a range the server refuses', () => {
      const granularity = (from: string) => InboxReportOverviewSchema.parse(call('GET', `/api/v1/inbox/reports/overview?from=${from}&to=2026-10-30`).body).granularity
      expect(granularity('2026-08-30')).toBe('day')
      expect(granularity('2026-08-29')).toBe('week')
      expect(granularity('2026-04-24')).toBe('week')
      expect(granularity('2026-04-23')).toBe('month')
      expect(call('GET', '/api/v1/inbox/reports/overview?from=2025-10-29&to=2026-10-30').status).toBe(422)
      expect(call('GET', '/api/v1/inbox/reports/overview?from=2026-10-30&to=2026-10-01').status).toBe(422)
      expect(call('GET', '/api/v1/inbox/reports/overview').status).toBe(422)
      expect(call('GET', `/api/v1/inbox/reports/overview?${RANGE}&channel_id=99`).status).toBe(404)
    })

    it('narrows the totals when an agent or a team is chosen', () => {
      const total = (extra: string) => InboxReportOverviewSchema.parse(call('GET', `/api/v1/inbox/reports/overview?${RANGE}${extra}`).body).totals.messages_in
      expect(total('&agent_id=5')).toBeLessThan(total(''))
      expect(total('&team_id=1')).toBeLessThan(total(''))
    })

    it('breaks down by agent, team and channel, with the unattributed row, and refuses the agent filter with by=agent', () => {
      const rows = (by: string) => InboxReportBreakdownSchema.parse(call('GET', `/api/v1/inbox/reports/breakdown?by=${by}&${RANGE}`).body).items
      expect(rows('agent').some(row => row.subject === null)).toBe(true)
      expect(rows('agent').map(row => row.metrics.conversations_resolved)).toEqual([...rows('agent').map(row => row.metrics.conversations_resolved)].sort((a, b) => b - a))
      expect(rows('team').map(row => row.subject?.name)).toEqual(expect.arrayContaining(['الاستقبال', 'المبيعات']))
      expect(rows('channel').map(row => row.subject?.name)).toEqual(expect.arrayContaining(['واتساب الاستقبال', 'تيك توك العيادة']))
      expect(call('GET', `/api/v1/inbox/reports/breakdown?by=agent&agent_id=5&${RANGE}`).status).toBe(422)
      expect(call('GET', `/api/v1/inbox/reports/breakdown?by=color&${RANGE}`).status).toBe(422)
    })

    it('exports the breakdown as a UTF-8 CSV with a byte order mark', () => {
      const answer = call('GET', `/api/v1/inbox/reports/export?by=agent&${RANGE}`) as unknown as { file: { filename: string; body: string } }
      expect(answer.file.filename).toBe('inbox-agent.csv')
      expect(answer.file.body.charCodeAt(0)).toBe(0xFEFF)
      expect(answer.file.body.split('\n')[0]).toContain('resolved')
    })

    it('serves costs with the billing currency, the free and paid split and the channel sync state', () => {
      const report = InboxCostReportSchema.parse(call('GET', `/api/v1/inbox/reports/costs?${RANGE}`).body)
      expect(report.currency).toBe('USD')
      expect(report.totals.volume).toBe(report.totals.paid_volume + report.totals.free_volume)
      expect(report.series).toHaveLength(30)
      expect(report.channels.map(row => row.channel.name)).toEqual(expect.arrayContaining(['واتساب الاستقبال', 'تيك توك العيادة']))
      expect(call('GET', '/api/v1/inbox/reports/costs?from=2026-10-01&to=2026-10-01&channel_id=99').status).toBe(404)
    })

    it('serves template analytics for a channel within 90 days and one template\'s detail with button clicks', () => {
      const range = 'from=2026-09-01&to=2026-10-30'
      expect(call('GET', `/api/v1/inbox/reports/templates?${range}`).status).toBe(422)
      const list = InboxTemplateAnalyticsListSchema.parse(call('GET', `/api/v1/inbox/reports/templates?channel_id=1&${range}`).body)
      expect(list.items.map(item => item.template.name)).toContain('appointment_reminder')
      expect(call('GET', '/api/v1/inbox/reports/templates?channel_id=1&from=2026-07-01&to=2026-10-30').status).toBe(422)
      const detail = InboxTemplateAnalyticsDetailSchema.parse(call('GET', `/api/v1/inbox/reports/templates/1?${range}`).body)
      expect(detail.series).toHaveLength(60)
      expect(detail.buttons.map(button => button.type)).toEqual(['quick_reply', 'url'])
      expect(call('GET', `/api/v1/inbox/reports/templates/99?${range}`).status).toBe(404)
    })
  })
})

describe('inbox audit mock: catalog and orders', () => {
  beforeEach(() => resetInboxPreview())
  it('serves contract-valid catalogs, items, channel commerce and the picker', () => {
    expect(InboxCatalogListSchema.parse(call('GET', '/api/v1/inbox/catalogs').body).items[0]!.counts.items).toBe(6)
    expect(InboxCatalogSchema.parse(call('GET', '/api/v1/inbox/catalogs/1').body).channels).toHaveLength(1)
    expect(InboxCatalogItemListSchema.parse(call('GET', '/api/v1/inbox/catalogs/1/items').body).total).toBe(6)
    expect(InboxCatalogItemSchema.parse(call('GET', '/api/v1/inbox/catalog-items/1').body).price).toBe(51.75)
    expect(InboxChannelCommerceSchema.parse(call('GET', '/api/v1/inbox/channels/1/commerce').body).catalog).toEqual({ id: 1, name: 'كتالوج المتجر' })
    expect(InboxCatalogPickItemListSchema.parse(call('GET', '/api/v1/inbox/conversations/1/catalog-items').body).items.map(item => item.product_retailer_id)).toEqual(['wv-101', 'wv-102', 'wv-104'])
  })

  it('filters the items and refuses what Meta or the server refuses', () => {
    const items = (query: string) => (call('GET', `/api/v1/inbox/catalogs/1/items?${query}`).body as { items: { id: number }[] }).items.map(item => item.id)
    expect(items('sync_state=error')).toEqual([5])
    expect(items('review_status=rejected')).toEqual([6])
    expect(items('q=قهوة')).toEqual([1])
    expect(call('POST', '/api/v1/inbox/catalogs', { channel_id: 1, meta_catalog_id: '1234567', connect: true, brand: 'x', default_link: null }).status).toBe(409)
  })

  it('connects a checked catalog and maps provider refusals', () => {
    call('DELETE', '/api/v1/inbox/catalogs/1')
    const body = { channel_id: 1, connect: true, brand: 'متجر', default_link: null }
    expect(call('POST', '/api/v1/inbox/catalogs', { ...body, meta_catalog_id: '1234000' }).body).toMatchObject({ field: 'meta_catalog_id' })
    expect(call('POST', '/api/v1/inbox/catalogs', { ...body, meta_catalog_id: '1234999' }).body).toMatchObject({ code: 'provider_permission' })
    const created = call('POST', '/api/v1/inbox/catalogs', { ...body, meta_catalog_id: '1234567' })
    expect(created.status).toBe(201)
    expect(InboxCatalogSchema.parse(created.body).state).toBe('connected')
    expect(call('GET', '/api/v1/inbox/conversations/1/catalog-items').status).toBe(200)
  })

  it('lists a product of the products service, and refuses what the server refuses', () => {
    expect(call('POST', '/api/v1/inbox/catalogs/1/items', { product_id: 204 }).body).toMatchObject({ field: 'product_id' })
    expect(call('POST', '/api/v1/inbox/catalogs/1/items', { product_id: 999 }).status).toBe(404)
    expect(call('POST', '/api/v1/inbox/catalogs/1/items', {}).body).toMatchObject({ field: 'product_id' })
    expect(call('POST', '/api/v1/inbox/catalogs/1/items', { product: { name: 'منتج' } }).body).toMatchObject({ field: 'product' })
    const created = call('POST', '/api/v1/inbox/catalogs/1/items', { product_id: 201 })
    expect(created.status).toBe(201)
    expect(InboxCatalogItemSchema.parse(created.body)).toMatchObject({ product_retailer_id: 'wv-201', product: { id: 201 }, sync_state: 'pending', list_price: 22, price: 25.3 })
    expect(call('POST', '/api/v1/inbox/catalogs/1/items', { product_id: 201 }).status).toBe(409)
  })

  it('keeps the retailer id once synced and deletes an item', () => {
    expect(call('PATCH', '/api/v1/inbox/catalog-items/1', { product_retailer_id: 'other' }).status).toBe(422)
    expect(call('PATCH', '/api/v1/inbox/catalog-items/3', { product_retailer_id: 'other' }).status).toBe(200)
    expect(call('PATCH', '/api/v1/inbox/catalog-items/3', { product: { name: 'x' } }).body).toMatchObject({ field: 'product' })
    expect(call('DELETE', '/api/v1/inbox/catalog-items/3').status).toBe(204)
    expect(call('GET', '/api/v1/inbox/catalog-items/3').status).toBe(404)
  })

  it('keeps the paid notice on the channel and refuses an empty or too long text', () => {
    expect(InboxChannelCommerceSchema.parse(call('GET', '/api/v1/inbox/channels/1/commerce').body)).toMatchObject({ paid_notice_enabled: true, paid_notice_text: expect.stringContaining('{reference}') })
    expect(InboxChannelCommerceSchema.parse(call('PATCH', '/api/v1/inbox/channels/1/commerce', { paid_notice_enabled: false, paid_notice_text: 'شكرًا {reference}' }).body)).toMatchObject({ paid_notice_enabled: false, paid_notice_text: 'شكرًا {reference}' })
    expect(call('PATCH', '/api/v1/inbox/channels/1/commerce', { paid_notice_text: ' ' }).body).toMatchObject({ field: 'paid_notice_text' })
    expect(call('PATCH', '/api/v1/inbox/channels/1/commerce', { paid_notice_text: 'x'.repeat(1025) }).status).toBe(422)
  })

  it('toggles a number\'s switches', () => {
    expect(InboxChannelCommerceSchema.parse(call('PATCH', '/api/v1/inbox/channels/1/commerce', { catalog_visible: true }).body).catalog_visible).toBe(true)
  })

  it('sends product messages inside the window, only with synced products', () => {
    const list = { type: 'product_list', header: 'عروض', body: 'اختر', footer: null, sections: [{ title: 'المنتجات', product_retailer_ids: ['wv-101', 'wv-102'] }] }
    const sent = InboxMessageSchema.parse(call('POST', '/api/v1/inbox/conversations/1/messages', { commerce: list }).body)
    expect(sent).toMatchObject({ kind: 'product_list', commerce: { type: 'sent', products: [{ product_retailer_id: 'wv-101' }, { product_retailer_id: 'wv-102' }] } })
    expect(call('POST', '/api/v1/inbox/conversations/1/messages', { commerce: { ...list, sections: [{ title: 'م', product_retailer_ids: ['wv-103'] }] } }).body).toMatchObject({ field: 'commerce' })
    expect(call('POST', '/api/v1/inbox/conversations/2/messages', { commerce: list }).status).toBe(422)
    expect(InboxMessageSchema.parse(call('POST', '/api/v1/inbox/conversations/1/messages', { commerce: { type: 'product', body: null, footer: null, product_retailer_id: 'wv-101' } }).body).kind).toBe('product')
  })

  it('shows the seeded cart and the commerce kinds in a thread', () => {
    const items = InboxMessageListSchema.parse(call('GET', '/api/v1/inbox/conversations/4/messages?limit=100').body).items
    expect(items.map(item => item.commerce?.type).filter(Boolean)).toEqual(['sent', 'inquiry', 'order'])
    const cart = items.find(item => item.commerce?.type === 'order')!.commerce as { order: { id: number; state: string } | null; lines: { product: unknown }[] }
    expect(cart.order).toMatchObject({ state: 'cart' })
    expect(cart.lines.map(line => line.product === null)).toEqual([false, false, true])
  })

  it('lists orders and edits a cart, refusing a locked one', () => {
    expect(InboxOrderListSchema.parse(call('GET', '/api/v1/inbox/orders').body).total).toBe(1)
    expect(InboxOrderListSchema.parse(call('GET', '/api/v1/inbox/conversations/4/orders').body).total).toBe(1)
    expect(InboxOrderListSchema.parse(call('GET', '/api/v1/inbox/orders?state=ordered').body).total).toBe(0)
    const order = InboxOrderSchema.parse(call('GET', '/api/v1/inbox/orders/1').body)
    expect(order).toMatchObject({ state: 'cart', price_changed: true })
    const patched = InboxOrderSchema.parse(call('PATCH', '/api/v1/inbox/orders/1', { lines: [{ id: order.lines[0]!.id, quantity: 3 }, { catalog_item_id: 2, quantity: 1 }] }).body)
    expect(patched.lines.map(line => line.quantity)).toEqual([3, 1])
  })

  it('builds an order for the customer, checks it out once, takes payment and cancels', () => {
    const made = InboxOrderSchema.parse(call('POST', '/api/v1/inbox/conversations/1/orders', { lines: [{ catalog_item_id: 1, quantity: 2 }] }).body)
    expect(made).toMatchObject({ state: 'cart', message_id: null, total: 103.5 })
    const result = InboxOrderCheckoutResultSchema.parse(call('POST', `/api/v1/inbox/orders/${made.id}/checkout`, {}).body)
    expect(result.order).toMatchObject({ state: 'ordered', payment: { status: 'payable' } })
    expect(result.order.reference).toMatch(/^S\d{5}$/)
    const again = InboxOrderCheckoutResultSchema.parse(call('POST', `/api/v1/inbox/orders/${made.id}/checkout`, {}).body)
    expect(again.order.reference).toBe(result.order.reference)
    expect(call('PATCH', `/api/v1/inbox/orders/${made.id}`, { lines: [{ id: made.lines[0]!.id, quantity: 1 }] }).status).toBe(409)
    expect(InboxOrderSchema.parse(call('POST', `/api/v1/inbox/__mock/orders/${made.id}/paid`).body).payment?.status).toBe('paid')
    expect(call('POST', `/api/v1/inbox/orders/${made.id}/checkout`, {}).status).toBe(409)
    const notes = InboxMessageListSchema.parse(call('GET', '/api/v1/inbox/conversations/1/messages?limit=100').body).items.filter(item => item.direction === 'note')
    expect(notes.at(-1)!.body).toContain(result.order.reference!)
  })

  it('refuses a checkout with an unknown line, and after the window asks for a pay-link template', () => {
    expect(call('POST', '/api/v1/inbox/orders/1/checkout', {}).body).toMatchObject({ field: 'lines' })
    const closed = InboxOrderSchema.parse(call('POST', '/api/v1/inbox/conversations/2/orders', { lines: [{ catalog_item_id: 1, quantity: 1 }] }).body)
    expect(call('POST', `/api/v1/inbox/orders/${closed.id}/checkout`, {}).body).toMatchObject({ code: 'window_closed' })
    expect(call('POST', `/api/v1/inbox/orders/${closed.id}/checkout`, { template_id: 1 }).body).toMatchObject({ field: 'template_id' })
    expect(InboxOrderCheckoutResultSchema.parse(call('POST', `/api/v1/inbox/orders/${closed.id}/checkout`, { template_id: 8 }).body).order.state).toBe('ordered')
  })

  it('asks which customer an unlinked contact is, and creates nothing until the agent says', () => {
    const made = InboxOrderSchema.parse(call('POST', '/api/v1/inbox/conversations/3/orders', { lines: [{ catalog_item_id: 1, quantity: 1 }] }).body)
    const path = `/api/v1/inbox/orders/${made.id}/checkout`
    const conflict = call('POST', path, {})
    expect(conflict.status).toBe(409)
    const error = ApiErrorSchema.parse(conflict.body)
    expect(error.code).toBe('conflict')
    expect(CustomerConflictDetailsSchema.parse(error.details).candidates.map(candidate => candidate.id)).toEqual([41, 42])
    expect(InboxOrderSchema.parse(call('GET', `/api/v1/inbox/orders/${made.id}`).body).state).toBe('cart')
    expect(call('POST', path, { customer_id: 41, create_new: true }).status).toBe(422)
    expect(call('POST', path, { customer_id: 99 }).status).toBe(404)
    expect(InboxOrderCheckoutResultSchema.parse(call('POST', path, { customer_id: 42 }).body).order.state).toBe('ordered')
  })

  it('accepts any visible customer, not only the matching ones, as the server does', () => {
    const made = InboxOrderSchema.parse(call('POST', '/api/v1/inbox/conversations/3/orders', { lines: [{ catalog_item_id: 1, quantity: 1 }] }).body)
    expect(InboxOrderCheckoutResultSchema.parse(call('POST', `/api/v1/inbox/orders/${made.id}/checkout`, { customer_id: 7 }).body).order.state).toBe('ordered')
  })

  it('lets the agent ask for a new customer, and asks nothing of a contact that is linked afterwards', () => {
    const first = InboxOrderSchema.parse(call('POST', '/api/v1/inbox/conversations/3/orders', { lines: [{ catalog_item_id: 1, quantity: 1 }] }).body)
    expect(InboxOrderCheckoutResultSchema.parse(call('POST', `/api/v1/inbox/orders/${first.id}/checkout`, { create_new: true }).body).order.state).toBe('ordered')
    const second = InboxOrderSchema.parse(call('POST', '/api/v1/inbox/conversations/3/orders', { lines: [{ catalog_item_id: 2, quantity: 1 }] }).body)
    expect(InboxOrderCheckoutResultSchema.parse(call('POST', `/api/v1/inbox/orders/${second.id}/checkout`, {}).body).order.state).toBe('ordered')
  })

  it('refuses a contact whose stored phone is invalid unless the agent names a customer', () => {
    const made = InboxOrderSchema.parse(call('POST', '/api/v1/inbox/conversations/4/orders', { lines: [{ catalog_item_id: 1, quantity: 1 }] }).body)
    const path = `/api/v1/inbox/orders/${made.id}/checkout`
    expect(call('POST', path, {}).body).toMatchObject({ code: 'invalid_phone' })
    expect(call('POST', path, { create_new: true }).status).toBe(422)
    expect(InboxOrderCheckoutResultSchema.parse(call('POST', path, { customer_id: 7 }).body).order.state).toBe('ordered')
  })

  it('dismisses a cart, cancels an unpaid order, and receives a customer cart', () => {
    expect(InboxOrderSchema.parse(call('POST', '/api/v1/inbox/orders/1/cancel').body).state).toBe('dismissed')
    const cart = call('POST', '/api/v1/inbox/__mock/conversations/1/cart', { lines: [{ retailer_id: 'wv-101', quantity: 1 }], text: 'أريد' }).body as { order: { id: number } }
    const messages = InboxMessageListSchema.parse(call('GET', '/api/v1/inbox/conversations/1/messages?limit=100').body).items
    expect(messages.at(-1)).toMatchObject({ kind: 'order', direction: 'in', commerce: { type: 'order', order: { id: cart.order.id, state: 'cart' } } })
  })
})

describe('inbox campaigns mock', () => {
  beforeEach(() => resetInboxPreview())
  const csv = (text: string) => Buffer.from(text, 'utf8').toString('base64')
  const body = (path: string) => call('GET', path).body
  const params = [
    { location: 'body', position: 1, source: 'contact_first_name', value: 'عميلنا' },
    { location: 'body', position: 2, source: 'static', value: 'الخميس' },
    { location: 'button', position: 1, source: 'static', value: '4521' },
  ]
  const write = { name: 'جديدة', channel_id: 1, template_id: 1, audience_id: 1, params, header_attachment_id: null, scheduled_at: null, send_within_hours: false, daily_cap: 0 }

  it('serves contract-valid campaign lists, details, recipients and settings', () => {
    const list = InboxCampaignListSchema.parse(body('/api/v1/inbox/campaigns'))
    expect(list.items.map(item => item.state)).toEqual(['draft', 'running', 'done'])
    expect(InboxCampaignListSchema.parse(body('/api/v1/inbox/campaigns?state=done')).total).toBe(1)
    const done = InboxCampaignSchema.parse(body('/api/v1/inbox/campaigns/1'))
    expect(done.stats).toMatchObject({ total: 6, skipped: 1, failed: 2, unsubscribed: 1, replied: 1 })
    const recipients = InboxCampaignRecipientListSchema.parse(body('/api/v1/inbox/campaigns/1/recipients?failure=frequency_capped'))
    expect(recipients.items.map(item => item.can_retry)).toEqual([true])
    expect(InboxCampaignSettingsSchema.parse(body('/api/v1/settings/inbox/campaigns')).consent_policy).toBe('opted_in_only')
  })

  it('moves a running campaign on every read until it is done', () => {
    const before = InboxCampaignSchema.parse(body('/api/v1/inbox/campaigns/2')).stats
    for (let step = 0; step < 6; step += 1) body('/api/v1/inbox/campaigns/2')
    const after = InboxCampaignSchema.parse(body('/api/v1/inbox/campaigns/2'))
    expect(after.stats.pending).toBeLessThan(before.pending)
    expect(after.stats.delivered + after.stats.read).toBeGreaterThan(before.delivered + before.read)
    for (let step = 0; step < 12; step += 1) body('/api/v1/inbox/campaigns/2')
    expect(InboxCampaignSchema.parse(body('/api/v1/inbox/campaigns/2')).state).toBe('done')
  })

  it('creates, launches and pauses a campaign, refusing what the server refuses', () => {
    expect(call('POST', '/api/v1/inbox/campaigns', { ...write, params: params.slice(0, 2) }).status).toBe(422)
    expect(call('POST', '/api/v1/inbox/campaigns', { ...write, template_id: 4 }).status).toBe(422)
    expect(call('POST', '/api/v1/inbox/campaigns', { ...write, scheduled_at: '2020-01-01T00:00:00Z' }).status).toBe(422)
    const created = call('POST', '/api/v1/inbox/campaigns', write)
    expect(created.status).toBe(201)
    const id = InboxCampaignSchema.parse(created.body).id
    expect(call('PATCH', `/api/v1/inbox/campaigns/${id}`, { daily_cap: 5 }).status).toBe(200)
    const launched = InboxCampaignSchema.parse(call('POST', `/api/v1/inbox/campaigns/${id}/launch`).body)
    expect(launched.state).toBe('running')
    expect(launched.stats.total).toBeGreaterThan(0)
    expect(call('DELETE', `/api/v1/inbox/campaigns/${id}`).status).toBe(422)
    expect(call('PATCH', `/api/v1/inbox/campaigns/${id}`, { template_id: 2 }).status).toBe(422)
    expect(InboxCampaignSchema.parse(call('POST', `/api/v1/inbox/campaigns/${id}/pause`).body)).toMatchObject({ state: 'paused', pause_reason: 'manual' })
    expect(call('PATCH', `/api/v1/inbox/campaigns/${id}`, { template_id: 2 }).status).toBe(422)
    expect(call('PATCH', `/api/v1/inbox/campaigns/${id}`, { name: 'اسم آخر' }).status).toBe(200)
    expect(InboxCampaignSchema.parse(call('POST', `/api/v1/inbox/campaigns/${id}/cancel`).body).state).toBe('cancelled')
  })

  it('retries only the frequency-capped recipients old enough', () => {
    expect(InboxCampaignSchema.parse(call('POST', '/api/v1/inbox/campaigns/1/retry').body).state).toBe('running')
    expect(call('POST', '/api/v1/inbox/campaigns/3/retry').status).toBe(422)
  })

  it('renders a preview for a sample contact and lists the placeholders without a value', () => {
    const request = { template_id: 1, params: [{ location: 'body', position: 1, source: 'contact_first_name', value: null }], contact_id: 3 }
    const preview = InboxCampaignPreviewSchema.parse(call('POST', '/api/v1/inbox/campaigns/preview', request).body)
    expect(preview.body).toContain('منى')
    expect(preview.missing.map(item => item.position)).toContain(2)
    expect(call('POST', '/api/v1/inbox/campaigns/preview', { template_id: 99, params: [] }).status).toBe(404)
  })

  it('sends a test only to a contact the consent policy allows', () => {
    expect(InboxCampaignTestResultSchema.parse(call('POST', '/api/v1/inbox/campaigns/3/test', { contact_id: 1 }).body).conversation_id).toBe(1)
    expect(call('POST', '/api/v1/inbox/campaigns/3/test', { contact_id: 4 }).status).toBe(422)
  })

  it('serves audiences with live counts and members, and refuses to delete one a campaign uses', () => {
    const list = InboxAudienceListSchema.parse(body('/api/v1/inbox/audiences'))
    expect(list.items[0]).toMatchObject({ name: 'عملاء الحجز', contact_count: 6 })
    expect(list.items[0]!.reachable_count).toBeLessThan(list.items[0]!.contact_count)
    const members = InboxAudienceMemberListSchema.parse(body('/api/v1/inbox/audiences/1/members?consent=opted_in'))
    expect(members.items.every(item => item.consent === 'opted_in')).toBe(true)
    const created = call('POST', '/api/v1/inbox/audiences', { name: 'جديد', tag_ids: [1], tag_match: 'any', exclude_tag_ids: [], active_within_days: 0 })
    expect(created.status).toBe(201)
    expect(call('POST', '/api/v1/inbox/audiences', { name: 'جديد', tag_ids: [], tag_match: 'any', exclude_tag_ids: [], active_within_days: 0 }).status).toBe(422)
    expect(call('DELETE', '/api/v1/inbox/audiences/1').status).toBe(422)
    expect(call('DELETE', `/api/v1/inbox/audiences/${InboxAudienceSchema.parse(created.body).id}`).status).toBe(204)
  })

  it('records consent with its proof and keeps an opt-out through an import', () => {
    expect(call('PATCH', '/api/v1/inbox/contacts/4/marketing', { consent: { state: 'opted_in', note: ' ' } }).status).toBe(422)
    const optedIn = InboxContactMarketingSchema.parse(call('PATCH', '/api/v1/inbox/contacts/4/marketing', { consent: { state: 'opted_in', note: 'طلب في العيادة' }, tag_ids: [2] }).body)
    expect(optedIn).toMatchObject({ consent: 'opted_in', consent_source: 'agent' })
    expect(optedIn.tags.map(tag => tag.id)).toEqual([2])
    expect(InboxContactMarketingSchema.parse(body('/api/v1/inbox/contacts/2/marketing')).history.map(event => event.state)).toEqual(['opted_out', 'opted_in'])
    const imported = InboxContactImportResultSchema.parse(call('POST', '/api/v1/inbox/contacts/import', {
      name: 'c.csv', data: csv('\uFEFFphone,name\n0500000002,فهد\n0512345678,جديد\nabc,خطأ'), tag_ids: [2], consent: 'opted_in', consent_note: 'قائمة',
    }).body)
    expect(imported).toMatchObject({ created: 1, updated: 1, skipped: 1 })
    expect(imported.errors).toEqual([{ line: 4, message: expect.any(String) }])
    expect(InboxContactMarketingSchema.parse(body('/api/v1/inbox/contacts/2/marketing')).consent).toBe('opted_out')
    expect(call('POST', '/api/v1/inbox/contacts/import', { name: 'c.csv', data: csv('phone\n1'), tag_ids: [], consent: 'opted_in' }).status).toBe(422)
  })

  it('serves channel sending health, switches the API and refreshes from Meta', () => {
    expect(InboxChannelSendingSchema.parse(body('/api/v1/inbox/channels/1/sending'))).toMatchObject({ messaging_limit: 'tier_2k', marketing_api: 'cloud_api' })
    expect(InboxChannelSendingSchema.parse(call('PATCH', '/api/v1/inbox/channels/1/sending', { marketing_api: 'marketing_messages' }).body).marketing_api).toBe('marketing_messages')
    expect(call('PATCH', '/api/v1/inbox/channels/1/sending', { marketing_api: 'x' }).status).toBe(422)
    expect(InboxChannelSendingSchema.parse(call('POST', '/api/v1/inbox/channels/1/sending/refresh').body).checked_at).not.toBeNull()
    expect(call('GET', '/api/v1/inbox/channels/9/sending').status).toBe(404)
  })

  it('uploads a header file and keeps settings edits', () => {
    const upload = call('POST', '/api/v1/inbox/campaigns/uploads', { name: 'a.jpg', mimetype: 'image/jpeg', data: 'QUJD' })
    expect(InboxAttachmentSchema.parse(upload.body).name).toBe('a.jpg')
    expect(InboxCampaignSettingsSchema.parse(call('PATCH', '/api/v1/settings/inbox/campaigns', { consent_policy: 'not_opted_out' }).body).consent_policy).toBe('not_opted_out')
    expect(call('PATCH', '/api/v1/settings/inbox/campaigns', { default_country_code: '0' }).status).toBe(422)
  })

  describe('CRM bridge contracts and reset isolation', () => {
    beforeEach(() => {
      crmPreviewWrite('POST', '/api/v1/__mock/reset-crm', {})
      resetInboxPreview()
    })

    it('creates, reads, re-links and unlinks a conversation opportunity in the contract shape', () => {
      expect(ConversationOpportunityAnswerSchema.parse(call('GET', '/api/v1/inbox/conversations/1/opportunity').body)).toEqual({ opportunity: null, hidden: false })

      const created = CrmOpportunityRefSchema.parse(call('POST', '/api/v1/inbox/conversations/1/opportunity').body)
      expect(ConversationOpportunityAnswerSchema.parse(call('GET', '/api/v1/inbox/conversations/1/opportunity').body)).toEqual({ opportunity: created, hidden: false })
      const crmRecord = crmPreviewData(`/api/v1/crm/opportunities/${created.id}`, new URL(`http://localhost/api/v1/crm/opportunities/${created.id}`)) as { source: { name: string } | null }
      expect(crmRecord.source?.name).toBe('واتساب')
      const linkedConvs = InboxConversationListSchema.parse(crmPreviewData(`/api/v1/crm/opportunities/${created.id}/conversations`, new URL(`http://localhost/api/v1/crm/opportunities/${created.id}/conversations`)))
      expect(linkedConvs.items.map(item => item.id)).toEqual([1])

      const relinked = CrmOpportunityRefSchema.parse(call('PUT', '/api/v1/inbox/conversations/1/opportunity', { opportunity_id: 2 }).body)
      expect(relinked.id).toBe(2)
      expect(InboxConversationListSchema.parse(crmPreviewData(`/api/v1/crm/opportunities/${created.id}/conversations`, new URL(`http://localhost/api/v1/crm/opportunities/${created.id}/conversations`))).total).toBe(0)
      expect(InboxConversationListSchema.parse(crmPreviewData('/api/v1/crm/opportunities/2/conversations', new URL('http://localhost/api/v1/crm/opportunities/2/conversations'))).items.map(item => item.id)).toEqual([1])

      expect(call('DELETE', '/api/v1/inbox/conversations/1/opportunity').status).toBe(204)
      expect(ConversationOpportunityAnswerSchema.parse(call('GET', '/api/v1/inbox/conversations/1/opportunity').body)).toEqual({ opportunity: null, hidden: false })
      expect(InboxConversationListSchema.parse(crmPreviewData('/api/v1/crm/opportunities/2/conversations', new URL('http://localhost/api/v1/crm/opportunities/2/conversations'))).total).toBe(0)
    })

    it('enforces valid_phone and normalized duplicate_phone on CRM opportunity creation', () => {
      // Conversation 5 belongs to a TikTok contact with no phone number.
      const missingPhone = call('POST', '/api/v1/inbox/conversations/5/opportunity')
      expect(missingPhone).toMatchObject({ status: 422, body: { code: 'invalid', field: 'phone', details: { reason: 'invalid_phone' } } })

      // Seeded CRM opportunity #1 has phone 0501234567; +966501234567 normalizes to the same digits.
      const dup = crmPreviewWrite('POST', '/api/v1/crm/opportunities', { contact_name: 'مكرر', phone: '+966501234567', email: '' })
      expect(dup).toMatchObject({ status: 422, body: { code: 'invalid', field: 'phone', details: { reason: 'duplicate_phone' } } })

      const bad = crmPreviewWrite('POST', '/api/v1/crm/opportunities', { contact_name: 'خاطئ', phone: '123', email: '' })
      expect(bad).toMatchObject({ status: 422, body: { code: 'invalid', field: 'phone', details: { reason: 'invalid_phone' } } })
    })

    it('serves and updates channel CRM settings in the contract shape', () => {
      expect(InboxChannelCrmSettingsSchema.parse(call('GET', '/api/v1/inbox/channels/1/crm-settings').body)).toEqual({ channel_id: 1, opportunity_mode: 'manual' })
      expect(InboxChannelCrmSettingsSchema.parse(call('PATCH', '/api/v1/inbox/channels/1/crm-settings', { opportunity_mode: 'auto_first_message' }).body)).toEqual({ channel_id: 1, opportunity_mode: 'auto_first_message' })
      expect(call('PATCH', '/api/v1/inbox/channels/1/crm-settings', { opportunity_mode: 'auto' }).status).toBe(422)
      expect(call('GET', '/api/v1/inbox/channels/99/crm-settings').status).toBe(404)
    })

    it('keeps CRM and Inbox preview resets isolated in both directions', () => {
      const created = CrmOpportunityRefSchema.parse(call('POST', '/api/v1/inbox/conversations/1/opportunity').body)
      expect(InboxConversationListSchema.parse(crmPreviewData(`/api/v1/crm/opportunities/${created.id}/conversations`, new URL(`http://localhost/api/v1/crm/opportunities/${created.id}/conversations`))).total).toBe(1)

      // Resetting CRM clears Inbox's cached opportunity link too.
      crmPreviewWrite('POST', '/api/v1/__mock/reset-crm', {})
      expect(ConversationOpportunityAnswerSchema.parse(call('GET', '/api/v1/inbox/conversations/1/opportunity').body)).toEqual({ opportunity: null, hidden: false })

      // Linking to an existing CRM opportunity and then resetting Inbox clears CRM's linked conversations too.
      CrmOpportunityRefSchema.parse(call('PUT', '/api/v1/inbox/conversations/1/opportunity', { opportunity_id: 1 }).body)
      expect(InboxConversationListSchema.parse(crmPreviewData('/api/v1/crm/opportunities/1/conversations', new URL('http://localhost/api/v1/crm/opportunities/1/conversations'))).total).toBe(1)
      resetInboxPreview()
      expect(InboxConversationListSchema.parse(crmPreviewData('/api/v1/crm/opportunities/1/conversations', new URL('http://localhost/api/v1/crm/opportunities/1/conversations'))).total).toBe(0)
    })
  })
})
