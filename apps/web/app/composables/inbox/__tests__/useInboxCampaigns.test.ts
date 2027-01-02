import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mountScript } from '../../../components/inbox/__tests__/scriptHarness'
import * as presentation from '../inboxCampaignPresentation'
import * as campaignRoute from '../../../utils/inboxCampaignRoute'

type Options = {
  queryKey?: unknown; enabled?: unknown; refetchInterval?: unknown; queryFn?: (context?: { signal?: AbortSignal }) => unknown; mutationFn?: (input: never) => unknown
  onSuccess?: (data: unknown, input: unknown) => unknown
}
const seen: Options[] = []
const queryClient = { invalidateQueries: vi.fn(async () => {}), setQueryData: vi.fn(), removeQueries: vi.fn() }
vi.mock('@tanstack/vue-query', () => ({
  useQuery: (options: Options) => { seen.push(options); return {} },
  useMutation: (options: Options) => { seen.push(options); return {} },
  useQueryClient: () => queryClient,
  keepPreviousData: 'keep',
}))
vi.mock('../../../utils/attachmentFile', () => ({ fileToBase64: async () => 'QUJD' }))
vi.mock('@/modules/registry', () => ({ hasFeature: () => true }))
const $api = vi.fn(async (_path: string, _options?: unknown): Promise<unknown> => ({}))
vi.stubGlobal('useApi', () => ({ $api }))
vi.stubGlobal('useMe', () => ({ me: Vue.ref({}) }))
vi.stubGlobal('computed', Vue.computed)
vi.stubGlobal('toValue', Vue.toValue)

const hooks = await import('../useInboxCampaigns')
const last = () => seen.at(-1)!
const query = (state: string | undefined) => ({ state: { data: state ? { state } : undefined } })

beforeEach(() => {
  seen.length = 0
  $api.mockReset()
  $api.mockResolvedValue({})
  Object.values(queryClient).forEach(fn => fn.mockClear())
})

describe('campaign queries', () => {
  it('keeps every key under the inbox root so the bus invalidation refreshes them', () => {
    hooks.useInboxCampaign(4)
    hooks.useInboxAudience(2)
    hooks.useInboxChannelSending(1)
    hooks.useInboxContactMarketing(9)
    hooks.useInboxCampaignSettings()
    for (const entry of seen) expect(Vue.toValue(entry.queryKey as never) as unknown[]).toSatisfy((key: unknown[]) => key[0] === 'inbox')
  })

  it('refetches a campaign every ten seconds only while it is scheduled or running', () => {
    hooks.useInboxCampaign(4)
    const interval = last().refetchInterval as (q: unknown) => number | false
    expect(interval(query('running'))).toBe(10_000)
    expect(interval(query('scheduled'))).toBe(10_000)
    expect(interval(query('paused'))).toBe(false)
    expect(interval(query('done'))).toBe(false)
    expect(interval(query(undefined))).toBe(false)
  })

  it('polls the recipients only when the page asks for it', () => {
    const poll = Vue.ref(false)
    hooks.useInboxCampaignRecipients(4, { state: '', failure: '', q: '', offset: 0 }, poll)
    const interval = last().refetchInterval as () => number | false
    expect(interval()).toBe(false)
    poll.value = true
    expect(interval()).toBe(10_000)
  })

  it('lists campaigns with the URL filters and the page window', async () => {
    hooks.useInboxCampaignList({ state: 'running', channelId: 2, q: 'ش', offset: 20 })
    await last().queryFn!()
    expect($api).toHaveBeenCalledWith('/api/v1/inbox/campaigns', expect.objectContaining({ query: { state: 'running', channel_id: 2, q: 'ش', limit: 20, offset: 20 } }))
  })

  it('does not ask for a preview before a template is chosen', () => {
    hooks.useInboxCampaignPreview(null)
    expect(Vue.toValue(last().enabled as never)).toBe(false)
  })

  it('parses Meta and Twilio references and lists the WhatsApp channels of every state across every page', async () => {
    const entries = [
      { id: 1, company_id: 1, name: 'Meta', kind: 'whatsapp', state: 'connected' },
      { id: 2, company_id: 1, name: 'Twilio', kind: 'whatsapp', state: 'connected', provider: 'twilio', has_meta: false },
      { id: 3, company_id: 1, name: 'TikTok', kind: 'tiktok', state: 'connected' },
      { id: 4, company_id: 1, name: 'Disabled', kind: 'whatsapp', state: 'disabled' },
      { id: 5, company_id: 1, name: 'Draft', kind: 'whatsapp', state: 'draft' },
      { id: 6, company_id: 1, name: 'Error', kind: 'whatsapp', state: 'error' },
    ]
    $api.mockImplementationOnce(async (_path, options) => (options as { schema: { parse: (v: unknown) => unknown } }).schema.parse({ items: entries.slice(0, 2), total: 6 }))
    $api.mockImplementationOnce(async (_path, options) => (options as { schema: { parse: (v: unknown) => unknown } }).schema.parse({ items: entries.slice(2), total: 6 }))
    hooks.useInboxCampaignChannels()
    const result = await last().queryFn!({})
    expect(result).toEqual({ items: entries.filter(entry => entry.kind === 'whatsapp'), total: 5 })
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/automation/channels', expect.objectContaining({ query: { limit: 200, offset: 2 } }))
  })

  it('lets the campaign list filter past campaigns of a channel that was disabled since', async () => {
    $api.mockResolvedValueOnce({ items: [{ id: 1, company_id: 1, name: 'Main', kind: 'whatsapp', state: 'connected' }, { id: 4, company_id: 1, name: 'Retired', kind: 'whatsapp', state: 'disabled' }], total: 2 })
    hooks.useInboxCampaignChannels()
    const channels = await last().queryFn!({})
    const { state } = mountScript(new URL('../../../components/inbox/campaigns/InboxCampaignList.vue', import.meta.url), {
      ...presentation, ...campaignRoute, formatDateTime: String, returnToQuery: () => ({}), TEMPLATE_CATEGORY_TONE: {},
      useRoute: () => ({ path: '/inbox/campaigns', fullPath: '/inbox/campaigns', query: { channel_id: '4' } }), useRouter: () => ({ replace: vi.fn() }),
      useInboxCampaignChannels: () => ({ data: Vue.ref(channels) }),
      useInboxCampaignList: () => ({ data: Vue.ref({ items: [], total: 0 }), error: Vue.ref(null), isLoading: Vue.ref(false), isFetching: Vue.ref(false) }),
    }, {})
    expect(state.channelItems).toContainEqual({ value: String(state.filters.channelId), label: 'Retired' })
  })

  it('propagates channel request failures instead of turning them into empty choices', async () => {
    $api.mockRejectedValueOnce(new Error('forbidden'))
    hooks.useInboxCampaignChannels()
    await expect(last().queryFn!({})).rejects.toThrow('forbidden')
  })
})

describe('campaign mutations', () => {
  it('creates with POST and edits with PATCH, putting the answer in the cache', async () => {
    hooks.useSaveInboxCampaign()
    await last().mutationFn!({ body: { name: 'x' } } as never)
    expect($api).toHaveBeenCalledWith('/api/v1/inbox/campaigns', expect.objectContaining({ method: 'POST' }))
    await last().mutationFn!({ id: 4, body: { name: 'y' } } as never)
    expect($api).toHaveBeenCalledWith('/api/v1/inbox/campaigns/4', expect.objectContaining({ method: 'PATCH', body: { name: 'y' } }))
    await last().onSuccess!({ id: 4 }, {})
    expect(queryClient.setQueryData).toHaveBeenCalledWith(['inbox', 'campaigns', 'detail', 4], { id: 4 })
  })

  it.each(['launch', 'pause', 'resume', 'cancel', 'retry'] as const)('%s posts to its own route and replaces the cached campaign', async (action) => {
    hooks.useInboxCampaignAction(4)
    await last().mutationFn!(action as never)
    expect($api).toHaveBeenCalledWith(`/api/v1/inbox/campaigns/${action}`.replace('campaigns/', 'campaigns/4/'), expect.objectContaining({ method: 'POST' }))
    await last().onSuccess!({ id: 4 }, action)
    expect(queryClient.setQueryData).toHaveBeenCalledWith(['inbox', 'campaigns', 'detail', 4], { id: 4 })
  })

  it('sends a test to one contact', async () => {
    hooks.useTestInboxCampaign(4)
    await last().mutationFn!(7 as never)
    expect($api).toHaveBeenCalledWith('/api/v1/inbox/campaigns/4/test', expect.objectContaining({ method: 'POST', body: { contact_id: 7 } }))
  })

  it('uploads the header file as base64 JSON', async () => {
    hooks.useUploadInboxCampaignHeader()
    await last().mutationFn!({ name: 'a.jpg', type: 'image/jpeg' } as never)
    expect($api).toHaveBeenCalledWith('/api/v1/inbox/campaigns/uploads', expect.objectContaining({ method: 'POST', body: { name: 'a.jpg', mimetype: 'image/jpeg', data: 'QUJD' } }))
  })

  it('imports the contacts CSV and reloads the audience counts', async () => {
    hooks.useImportInboxContacts()
    const body = { name: 'c.csv', data: 'QUJD', tag_ids: [], consent: 'unknown' }
    await last().mutationFn!(body as never)
    expect($api).toHaveBeenCalledWith('/api/v1/inbox/contacts/import', expect.objectContaining({ method: 'POST', body }))
    await last().onSuccess!({}, body)
    expect(queryClient.invalidateQueries).toHaveBeenCalledWith({ queryKey: ['inbox', 'audiences'] })
  })

  it('patches the sending API and refreshes from Meta', async () => {
    hooks.usePatchInboxChannelSending(3)
    await last().mutationFn!({ marketing_api: 'marketing_messages' } as never)
    expect($api).toHaveBeenCalledWith('/api/v1/inbox/channels/3/sending', expect.objectContaining({ method: 'PATCH' }))
    hooks.useRefreshInboxChannelSending(3)
    await last().mutationFn!(undefined as never)
    expect($api).toHaveBeenCalledWith('/api/v1/inbox/channels/3/sending/refresh', expect.objectContaining({ method: 'POST' }))
  })

  it('patches a contact\'s consent and tags', async () => {
    hooks.usePatchInboxContactMarketing(9)
    await last().mutationFn!({ tag_ids: [1] } as never)
    expect($api).toHaveBeenCalledWith('/api/v1/inbox/contacts/9/marketing', expect.objectContaining({ method: 'PATCH', body: { tag_ids: [1] } }))
  })
})
