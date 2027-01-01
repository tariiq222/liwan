import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createInboxDrafts, emptyInboxDraft } from '../../../composables/inbox/inboxDrafts'
import { TWILIO_TEXT_MAX } from '../../../composables/inbox/inboxAutomation'
import { INBOX_CAPTION_MAX, inboxAcceptsCaption, inboxFileSize, inboxUploadAccept, inboxUploadProblem } from '../../../composables/inbox/inboxAttachments'
import { channelCarriesTemplates, inboxComposerActions } from '../../../composables/inbox/inboxComposerKind'
import { buildCommerceContent, emptyCommerceDraft } from '../../../composables/inbox/inboxCommerce'
import { buildInteractive, emptyInteractiveDraft } from '../../../composables/inbox/inboxInteractive'
import { buildLocation, emptyLocationDraft } from '../../../composables/inbox/inboxLocation'
import { TEMPLATE_CATEGORY_TONE, templatePreview } from '../../../composables/inbox/inboxTemplate'
import { HEADER_MEDIA_ACCEPT, buildTemplateReply, dynamicButtons, headerInput, templateReplyReady } from '../../../composables/inbox/inboxTemplateSend'
import { durationUnits, formatDuration } from '../../../composables/inbox/inboxReportCharts'
import { cannedSuggestions, replyWindowOpen, replyWindowRemaining, windowClosedDescriptionKey, windowClosedErrorKey } from '../../../composables/inbox/inboxWindow'
import { inboxTikTokErrorKey } from '../../../composables/inbox/inboxTikTok'
import { ApiError } from '../../../composables/useApi'
import { useInboxChannelRefusal, useInboxFlowsOpen } from '../../../composables/inbox/inboxFeatures'
import { CHANNEL_KIND_FEATURE } from '../../../composables/inbox/inboxChannelKind'
import { identity } from '../../../utils/__tests__/renderGated'

const filename = new URL('../InboxComposer.vue', import.meta.url).pathname
const desktop = Vue.ref(true)
const NOW = Date.parse('2026-10-28T12:00:00Z')
const TEMPLATE = {
  id: 7, name: 'reminder', language: 'ar', category: 'utility', status: 'approved', status_reason: null, quality: 'green', header: null,
  body: 'مرحبا {{1}}', body_examples: ['فهد'], footer: null, buttons: [], add_security_recommendation: false, code_expiration_minutes: null, param_count: 1, editable: true, otp_button_text: null, supported: true,
}

// The component script is compiled and run against stubbed composables, as the other component tests do.

function mountComposer(endsAt: string | null, store = new Map<string, string>(), template: Record<string, unknown> = TEMPLATE, kind: 'whatsapp' | 'tiktok' = 'whatsapp', capabilities: string[] = [], provider?: 'twilio', kindWritable = true, retained: string[] = []) {
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'inbox-composer' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const inboxDrafts = createInboxDrafts(() => ({ getItem: k => store.get(k) ?? null, setItem: (k, v) => void store.set(k, v), removeItem: k => void store.delete(k) }))
  const sendReply = vi.fn(async (_body: Record<string, unknown>) => ({}))
  const sendNote = vi.fn(async (_body: Record<string, unknown>) => ({}))
  const mounted: Array<() => void> = []
  const unmounting: Array<() => void> = []
  const notifyTyping = vi.fn()
  const uploadInboxFile = vi.fn(async (file: { name: string; size: number; type: string }) => ({ id: 41, name: file.name, mimetype: file.type, size: file.size }))
  const emitted: Array<[string, unknown]> = []
  const toast = vi.fn()
  // Reading the identity again is what turns the module off for the screen.
  const off = Vue.ref(!kindWritable)
  const refresh = vi.fn(async () => { off.value = true })
  vi.stubGlobal('useMe', () => ({ me: Vue.ref(identity(true, undefined, [], retained)), refresh }))
  vi.stubGlobal('computed', Vue.computed)
  const bindings = {
    _defineComponent: Vue.defineComponent, _unref: Vue.unref, ref: Vue.ref, reactive: Vue.reactive, computed: Vue.computed, watch: Vue.watch,
    onMounted: (fn: () => void) => mounted.push(fn), onBeforeUnmount: (fn: () => void) => unmounting.push(fn),
    useI18n: () => ({ t: (key: string, params?: { time?: string }) => params?.time ? `${key}:${params.time}` : key, locale: Vue.ref('en') }), durationUnits, formatDuration, replyWindowRemaining, useHydrated: () => Vue.ref(true), useToast: () => ({ add: toast }), useMe: () => ({ me: Vue.ref({ id: 3 }) }), useAccess: () => ({ can: (key: string) => capabilities.includes(key) }),
    useInboxChannelKindOff: () => off, useInboxChannelRefusal, useInboxFlowsOpen, InboxChannelOffNotice: {},
    useMediaQuery: () => desktop, ApiError, InboxTemplatePicker: {}, TWILIO_TEXT_MAX, useInboxTyping: () => notifyTyping, useUploadInboxFile: () => ({ mutateAsync: uploadInboxFile }), INBOX_CAPTION_MAX, inboxAcceptsCaption, inboxFileSize, inboxUploadProblem,
    inboxUploadAccept, channelCarriesTemplates, inboxComposerActions, windowClosedDescriptionKey, windowClosedErrorKey, inboxTikTokErrorKey, emptyInboxDraft,
    buildCommerceContent, emptyCommerceDraft, buildInteractive, emptyInteractiveDraft, buildLocation, emptyLocationDraft,
    inboxDrafts, cannedSuggestions, replyWindowOpen, templatePreview, TEMPLATE_CATEGORY_TONE, HEADER_MEDIA_ACCEPT, buildTemplateReply, dynamicButtons, headerInput, templateReplyReady,
    useSendInboxReply: () => ({ mutateAsync: sendReply, isPending: Vue.ref(false) }), useSendInboxNote: () => ({ mutateAsync: sendNote, isPending: Vue.ref(false) }),
    useInboxCannedReplies: () => ({ data: Vue.ref({ items: [], total: 0 }) }),
  }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const props = Vue.reactive({ conversation: { id: 5, channel: { id: 1, kind, provider }, reply_window_ends_at: endsAt, image_send_capable: true }, replyTo: null as { id: number; preview: string } | null })
  const scope = Vue.effectScope()
  const state = scope.run(() => component.setup(props, { expose: () => {}, emit: (name: string, value: unknown) => { emitted.push([name, value]); if (name === 'update:replyTo') props.replyTo = value as typeof props.replyTo } }))
  for (const fn of mounted) fn()
  // The picker reads the chosen template by id and hands it to the composer; with no render here the test does the same.
  const choose = () => { state.templateId.value = template.id; state.selectedTemplate.value = template }
  const unchoose = () => { state.templateId.value = null; state.selectedTemplate.value = null }
  return { refresh, state, props, choose, unchoose, store, sendReply, sendNote, inboxDrafts, notifyTyping, uploadInboxFile, emitted, toast, unmount: () => { for (const fn of unmounting) fn(); scope.stop() } }
}

describe('InboxComposer', () => {
  it('shows the send label from 768px and only as aria-label and tooltip below it', () => {
    const { state } = mountComposer('2026-10-28T20:00:00Z')
    expect(state.sendLabel.value).toBe('inbox.composer.send')
    expect(state.isDesktop.value).toBe(true)
    desktop.value = false
    expect(state.isDesktop.value).toBe(false)
    expect(state.sendLabel.value).toBe('inbox.composer.send')
    state.mode.value = 'note'
    expect(state.sendLabel.value).toBe('inbox.composer.saveNote')
    desktop.value = true
    const source = readFileSync(filename, 'utf8')
    expect(source).toContain(':label="isDesktop ? sendLabel : undefined" :aria-label="sendLabel"')
  })
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW) })
  afterEach(() => vi.useRealTimers())

  it('switches to the template picker when the reply window expires, without any other change', async () => {
    const { state, unmount } = mountComposer('2026-10-28T12:00:10Z')
    expect(state.templateMode.value).toBe(false)
    vi.advanceTimersByTime(9_000)
    expect(state.templateMode.value).toBe(false)
    vi.advanceTimersByTime(2_000)
    expect(state.templateMode.value).toBe(true)
    unmount()
  })

  it('reschedules when a new inbound message moves the window end, and stops its timer on unmount', async () => {
    const { state, props, unmount } = mountComposer('2026-10-28T12:00:10Z')
    props.conversation.reply_window_ends_at = '2026-10-28T12:01:00Z'
    await Vue.nextTick()
    vi.advanceTimersByTime(20_000)
    expect(state.templateMode.value).toBe(false)
    unmount()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('shows the time left to reply, warns under two hours and refreshes every minute', async () => {
    const { state, unmount } = mountComposer('2026-10-28T15:30:00Z')
    expect(state.remainingText.value).toBe('inbox.composer.windowRemaining:3 inbox.reports.units.hour')
    expect(state.remaining.value.warning).toBe(false)
    vi.advanceTimersByTime(90 * 60_000)
    expect(state.remainingText.value).toBe('inbox.composer.windowRemaining:2 inbox.reports.units.hour')
    vi.advanceTimersByTime(90 * 60_000)
    expect(state.remaining.value.warning).toBe(true)
    expect(state.remainingText.value).toBe('inbox.composer.windowRemaining:30 inbox.reports.units.minute')
    unmount()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('hides the countdown in note mode, with a closed window and with no window', () => {
    const { state } = mountComposer('2026-10-28T15:30:00Z')
    state.mode.value = 'note'
    expect(state.remaining.value).toBeNull()
    expect(mountComposer('2026-10-27T11:00:00Z').state.remaining.value).toBeNull()
    expect(mountComposer(null).state.remaining.value).toBeNull()
  })

  it('inserts a picked canned reply into the draft and closes the list', () => {
    const { state } = mountComposer('2026-10-28T20:00:00Z')
    state.cannedOpen.value = true
    state.pickCanned('شكرا لتواصلك')
    expect(state.draft.value).toBe('شكرا لتواصلك')
    expect(state.cannedOpen.value).toBe(false)
  })

  it('is in template mode at once when the window never opened or already closed', () => {
    expect(mountComposer(null).state.templateMode.value).toBe(true)
    expect(mountComposer('2026-10-27T11:00:00Z').state.templateMode.value).toBe(true)
  })

  it('offers a TikTok conversation a text, one image and a button card only', () => {
    const { state } = mountComposer('2026-10-28T20:00:00Z', new Map(), TEMPLATE, 'tiktok')
    expect(state.actions.value).toEqual(['attach', 'interactive'])
    expect(state.templateMode.value).toBe(false)
    expect(state.blockedWindow.value).toBe(false)
    expect(state.kind.value).toBe('tiktok')
  })

  it('turns the attachment control off on TikTok only when the conversation cannot send an image', () => {
    const { state, props } = mountComposer('2026-10-28T20:00:00Z', new Map(), TEMPLATE, 'tiktok')
    expect(state.imageBlocked.value).toBe(false)
    props.conversation.image_send_capable = false
    expect(state.imageBlocked.value).toBe(true)
    const whatsapp = mountComposer('2026-10-28T20:00:00Z')
    whatsapp.props.conversation.image_send_capable = false
    expect(whatsapp.state.imageBlocked.value).toBe(false)
  })

  it('carries no template and no reply once the TikTok window closed', () => {
    const { state } = mountComposer('2026-10-27T11:00:00Z', new Map(), TEMPLATE, 'tiktok')
    expect(state.templateMode.value).toBe(false)
    expect(state.closedWindow.value).toBe(true)
    expect(state.blockedWindow.value).toBe(true)
  })

  it('sends a TikTok image alone: no caption, so the typed text stays a draft', async () => {
    const { state, sendReply } = mountComposer('2026-10-28T20:00:00Z', new Map(), TEMPLATE, 'tiktok')
    await state.onFilePicked(file('صورة.png', 'image/png', 1024))
    state.draft.value = 'نص لا يُرسل مع الصورة'
    expect(state.captionAllowed.value).toBe(false)
    await state.submit()
    expect(sendReply).toHaveBeenCalledWith({ attachment_id: 41 })
    expect(state.draft.value).toBe('نص لا يُرسل مع الصورة')
  })

  it('refuses a TikTok attachment that is not a JPEG or PNG of up to 3 MB', async () => {
    const { state, uploadInboxFile } = mountComposer('2026-10-28T20:00:00Z', new Map(), TEMPLATE, 'tiktok')
    await state.onFilePicked(file('مستند.pdf', 'application/pdf', 1024))
    expect(uploadInboxFile).not.toHaveBeenCalled()
    expect(state.uploadError.value).toBe('inbox.composer.upload.unsupported')
    await state.onFilePicked(file('كبيرة.jpg', 'image/jpeg', 3 * 1048576 + 1))
    expect(uploadInboxFile).not.toHaveBeenCalled()
    expect(state.uploadError.value).toBe('inbox.composer.upload.tooLarge')
  })

  it('shows the translated reason of a refused TikTok reply', async () => {
    const { state, sendReply, toast } = mountComposer('2026-10-28T20:00:00Z', new Map(), TEMPLATE, 'tiktok')
    state.draft.value = 'رد'
    sendReply.mockRejectedValueOnce(Object.assign(new Error('refused'), { status: 422, details: { reason: 'inbox_tiktok_reply_limit' } }))
    await state.submit()
    expect(toast).toHaveBeenLastCalledWith({ title: 'inbox.tiktokErrors.inbox_tiktok_reply_limit', color: 'error' })
  })

  it('shows the closed-window line of the conversation kind when a send is refused for the window', async () => {
    const refused = Object.assign(new Error('refused'), { status: 422, details: { reason: 'inbox_window_closed' } })
    const tiktok = mountComposer('2026-10-28T20:00:00Z', new Map(), TEMPLATE, 'tiktok')
    tiktok.state.draft.value = 'رد'
    tiktok.sendReply.mockRejectedValueOnce(refused)
    await tiktok.state.submit()
    expect(tiktok.toast).toHaveBeenLastCalledWith({ title: 'inbox.inbox_window_closed.tiktok', color: 'error' })
    const whatsapp = mountComposer('2026-10-28T20:00:00Z')
    whatsapp.state.draft.value = 'رد'
    whatsapp.sendReply.mockRejectedValueOnce(refused)
    await whatsapp.state.submit()
    expect(whatsapp.toast).toHaveBeenLastCalledWith({ title: 'inbox.inbox_window_closed.whatsapp', color: 'error' })
  })

  it('stores reply and note drafts per conversation and restores them on the next mount', async () => {
    const first = mountComposer('2026-10-28T20:00:00Z')
    first.state.draft.value = 'مرحبا بك'
    first.state.mode.value = 'note'
    first.state.draft.value = 'ملاحظة'
    await Vue.nextTick()
    expect(first.inboxDrafts.get(3, 5)).toMatchObject({ reply: 'مرحبا بك', note: 'ملاحظة' })
    expect(first.inboxDrafts.get(3, 6).reply).toBe('')
    first.unmount()

    // The same user opening the same conversation again gets both texts back; another conversation starts empty.
    const reopened = mountComposer('2026-10-28T20:00:00Z', first.store)
    expect(reopened.state.draft.value).toBe('مرحبا بك')
    reopened.state.mode.value = 'note'
    expect(reopened.state.draft.value).toBe('ملاحظة')
  })

  it('clears the draft only after a successful send and keeps it when the send fails', async () => {
    const { state, sendReply, inboxDrafts } = mountComposer('2026-10-28T20:00:00Z')
    state.draft.value = 'رد'
    sendReply.mockRejectedValueOnce(new Error('closed'))
    await state.submit()
    expect(state.draft.value).toBe('رد')
    await Vue.nextTick()
    expect(inboxDrafts.get(3, 5).reply).toBe('رد')
    await state.submit()
    expect(sendReply).toHaveBeenLastCalledWith({ body: 'رد' })
    expect(state.draft.value).toBe('')
    await Vue.nextTick()
    expect(inboxDrafts.get(3, 5).reply).toBe('')
  })

  it('keeps template parameters as a draft and clears them after the template is sent', async () => {
    const { state, sendReply, inboxDrafts, choose } = mountComposer(null)
    choose()
    await Vue.nextTick()
    state.params.value = ['فهد']
    await Vue.nextTick()
    expect(inboxDrafts.get(3, 5)).toMatchObject({ templateId: 7, params: ['فهد'] })
    await state.submit()
    expect(sendReply).toHaveBeenCalledWith({ template_id: 7, params: ['فهد'] })
    await Vue.nextTick()
    expect(inboxDrafts.get(3, 5)).toMatchObject({ templateId: null, params: [] })
  })

  const file = (name: string, type: string, size: number) => ({ target: { files: [{ name, type, size }] } }) as unknown as Event

  it('refuses an image over 5 MB before any upload and says why', async () => {
    const { state, uploadInboxFile } = mountComposer('2026-10-28T20:00:00Z')
    await state.onFilePicked(file('كبيرة.png', 'image/png', 6 * 1048576))
    expect(uploadInboxFile).not.toHaveBeenCalled()
    expect(state.upload.value).toBeNull()
    expect(state.uploadError.value).toBe('inbox.composer.upload.tooLarge')
    await state.onFilePicked(file('ok.pdf', 'application/pdf', 10 * 1048576))
    expect(state.uploadError.value).toBe('')
    await state.onFilePicked(file('big.pdf', 'application/pdf', 10 * 1048576 + 1))
    expect(state.uploadError.value).toBe('inbox.composer.upload.tooLarge')
    await state.onFilePicked(file('ok.pdf', 'application/pdf', 10 * 1048576))
    expect(state.uploadError.value).toBe('')
  })

  it('uploads a file and sends it with the draft as caption and the quoted message', async () => {
    const { state, props, sendReply, uploadInboxFile } = mountComposer('2026-10-28T20:00:00Z')
    props.replyTo = { id: 9, preview: 'السؤال' }
    state.draft.value = 'تفضل'
    expect(state.quoted.value).toEqual({ id: 9, preview: 'السؤال' })
    await state.onFilePicked(file('خطة.pdf', 'application/pdf', 2048))
    expect(uploadInboxFile).toHaveBeenCalledWith(expect.objectContaining({ name: 'خطة.pdf' }))
    expect(state.canSend.value).toBe(true)
    await state.submit()
    expect(sendReply).toHaveBeenCalledWith({ attachment_id: 41, caption: 'تفضل', reply_to_id: 9 })
    expect(state.upload.value).toBeNull()
    expect(props.replyTo).toBeNull()
  })

  it('cannot send while a file is still uploading, and shows a 413 as the size message', async () => {
    const { state, uploadInboxFile } = mountComposer('2026-10-28T20:00:00Z')
    let finish: (value: unknown) => void = () => {}
    uploadInboxFile.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }) as never)
    const picking = state.onFilePicked(file('a.pdf', 'application/pdf', 10))
    expect(state.uploading.value).toBe(true)
    expect(state.canSend.value).toBe(false)
    finish({ id: 2, name: 'a.pdf', mimetype: 'application/pdf', size: 10 })
    await picking
    expect(state.canSend.value).toBe(true)
    uploadInboxFile.mockRejectedValueOnce(new ApiError(413, 'payload_too_large', 'refused'))
    await state.onFilePicked(file('b.pdf', 'application/pdf', 10))
    expect(state.uploadError.value).toBe('inbox.composer.upload.tooLargeServer')
    expect(state.upload.value).toBeNull()
  })

  it('sends a location only when the coordinates are valid and drops it when the panel closes', async () => {
    const { state, sendReply } = mountComposer('2026-10-28T20:00:00Z')
    state.togglePanel('location')
    expect(state.canSend.value).toBe(false)
    state.location.value = { ...emptyLocationDraft(), latitude: '24.7136', longitude: '46.6753', name: 'المكتب' }
    expect(state.canSend.value).toBe(true)
    await state.submit()
    expect(sendReply).toHaveBeenCalledWith({ location: { latitude: 24.7136, longitude: 46.6753, name: 'المكتب', address: null } })
    expect(state.panel.value).toBeNull()
    state.togglePanel('location')
    state.location.value = { ...emptyLocationDraft(), latitude: '1', longitude: '2' }
    state.togglePanel('location')
    state.togglePanel('location')
    expect(state.location.value.latitude).toBe('')
  })

  it('returns to text when a canned reply is picked with the location panel open', async () => {
    const { state, sendReply } = mountComposer('2026-10-28T20:00:00Z')
    state.togglePanel('location')
    state.location.value = { ...emptyLocationDraft(), latitude: '24.7', longitude: '46.6' }
    state.pickCanned('شكرا لتواصلك')
    expect(state.panel.value).toBeNull()
    expect(state.draft.value).toBe('شكرا لتواصلك')
    await state.submit()
    expect(sendReply).toHaveBeenCalledWith({ body: 'شكرا لتواصلك' })
  })

  it('keeps typed text that a location reply did not carry', async () => {
    const { state, sendReply, inboxDrafts } = mountComposer('2026-10-28T20:00:00Z')
    state.draft.value = 'نص لم يُرسل'
    state.togglePanel('location')
    state.location.value = { ...emptyLocationDraft(), latitude: '24.7', longitude: '46.6' }
    await state.submit()
    expect(sendReply).toHaveBeenCalledWith({ location: expect.objectContaining({ latitude: 24.7 }) })
    await Vue.nextTick()
    expect(state.draft.value).toBe('نص لم يُرسل')
    expect(inboxDrafts.get(3, 5).reply).toBe('نص لم يُرسل')
  })

  it('lets no message open a form while the forms module is off', () => {
    const forms = (retained: string[]) => mountComposer('2026-10-28T20:00:00Z', new Map(), TEMPLATE, 'whatsapp', [], undefined, true, retained).state.formsAvailable.value
    expect(forms([])).toBe(true)
    expect(forms(['inbox.flows'])).toBe(false)
  })

  it('sends an interactive message only when it respects the limits, and keeps it as a draft', async () => {
    const { state, sendReply, inboxDrafts } = mountComposer('2026-10-28T20:00:00Z')
    state.togglePanel('interactive')
    state.interactive.value = { ...emptyInteractiveDraft(), body: 'هل تؤكد؟', buttons: ['نعم', 'لا'] }
    await Vue.nextTick()
    expect(inboxDrafts.get(3, 5).interactive).toMatchObject({ body: 'هل تؤكد؟', buttons: ['نعم', 'لا'] })
    state.interactive.value.buttons[0] = 'x'.repeat(21)
    expect(state.canSend.value).toBe(false)
    state.interactive.value.buttons[0] = 'نعم'
    await state.submit()
    expect(sendReply).toHaveBeenCalledWith({ interactive: expect.objectContaining({ type: 'buttons', body: 'هل تؤكد؟' }) })
    await Vue.nextTick()
    expect(inboxDrafts.get(3, 5)).toEqual(emptyInboxDraft())
  })

  it('sends a product list only when it is complete, and clears the panel afterwards', async () => {
    const { state, sendReply } = mountComposer('2026-10-28T20:00:00Z')
    state.togglePanel('products')
    expect(state.canSend.value).toBe(false)
    Object.assign(state.commerce.value, { header: 'عروضنا', body: 'اختر ما يناسبك' })
    // The stubbed translator returns the key, which is longer than Meta's 24 characters, so the section is titled here.
    state.commerce.value.sections[0] = { title: 'منتجات', ids: ['wv-1', 'wv-2'] }
    expect(state.canSend.value).toBe(true)
    await state.submit()
    expect(sendReply).toHaveBeenCalledWith({ commerce: expect.objectContaining({ type: 'product_list', header: 'عروضنا', sections: [{ title: 'منتجات', product_retailer_ids: ['wv-1', 'wv-2'] }] }) })
    expect(state.panel.value).toBeNull()
  })

  it('restores a stored quoted message and an open panel on the next mount', async () => {
    const first = mountComposer('2026-10-28T20:00:00Z')
    first.props.replyTo = { id: 4, preview: 'سؤال' }
    first.state.togglePanel('location')
    first.state.location.value = { ...emptyLocationDraft(), latitude: '10', longitude: '20' }
    await Vue.nextTick()
    const reopened = mountComposer('2026-10-28T20:00:00Z', first.store)
    expect(reopened.emitted).toContainEqual(['update:replyTo', { id: 4, preview: 'سؤال' }])
    expect(reopened.state.panel.value).toBe('location')
    expect(reopened.state.location.value.latitude).toBe('10')
  })

  const key = (value: string) => ({ key: value, ctrlKey: false, metaKey: false, shiftKey: false, isComposing: false, preventDefault: () => {} }) as unknown as KeyboardEvent

  it('reports typing only on real keystrokes in a reply, never for a restored draft', async () => {
    const first = mountComposer('2026-10-28T20:00:00Z')
    first.state.draft.value = 'مسودة'
    await Vue.nextTick()
    const reopened = mountComposer('2026-10-28T20:00:00Z', first.store)
    expect(reopened.state.draft.value).toBe('مسودة')
    expect(reopened.notifyTyping).not.toHaveBeenCalled()
    expect(first.notifyTyping).not.toHaveBeenCalled()
    reopened.state.onKeydown(key('م'))
    expect(reopened.notifyTyping).toHaveBeenCalledTimes(1)
    reopened.state.onKeydown(key('Shift'))
    reopened.state.onKeydown(key('ArrowLeft'))
    expect(reopened.notifyTyping).toHaveBeenCalledTimes(1)
    reopened.state.mode.value = 'note'
    reopened.state.onKeydown(key('a'))
    expect(reopened.notifyTyping).toHaveBeenCalledTimes(1)
    const closed = mountComposer(null)
    closed.state.onKeydown(key('a'))
    expect(closed.notifyTyping).not.toHaveBeenCalled()
  })

  it('notifies typing from real Twilio reply keystrokes and keeps internal notes private', () => {
    const { state, notifyTyping, unmount } = mountComposer('2026-10-28T20:00:00Z', undefined, TEMPLATE, 'whatsapp', [], 'twilio')
    state.onKeydown(key('ArrowLeft'))
    expect(notifyTyping).not.toHaveBeenCalled()
    state.onKeydown(key('م'))
    expect(notifyTyping).toHaveBeenCalledTimes(1)
    state.mode.value = 'note'
    state.onKeydown(key('a'))
    expect(notifyTyping).toHaveBeenCalledTimes(1)
    unmount()
  })

  it('rejects an overlong Twilio reply without clearing its draft', async () => {
    const { state, sendReply, unmount } = mountComposer('2026-10-28T20:00:00Z', undefined, TEMPLATE, 'whatsapp', [], 'twilio')
    const tooLong = 'ت'.repeat(1601)
    state.draft.value = tooLong
    await state.submit()
    expect(sendReply).not.toHaveBeenCalled()
    expect(state.draft.value).toBe(tooLong)
    const allowed = 'ت'.repeat(1600)
    state.draft.value = allowed
    await state.submit()
    expect(sendReply).toHaveBeenCalledWith({ body: allowed })
    unmount()
  })

  it('sends Twilio documents by themselves, keeps draft text and allows image captions', async () => {
    const { state, sendReply, unmount } = mountComposer('2026-10-28T20:00:00Z', undefined, TEMPLATE, 'whatsapp', [], 'twilio')
    state.draft.value = 'تعليق'
    await state.onFilePicked(file('plan.pdf', 'application/pdf', 2048))
    expect(state.captionAllowed.value).toBe(false)
    await state.submit()
    expect(sendReply).toHaveBeenLastCalledWith({ attachment_id: 41 })
    expect(state.draft.value).toBe('تعليق')
    await state.onFilePicked(file('plan.png', 'image/png', 2048))
    expect(state.captionAllowed.value).toBe(true)
    await state.submit()
    expect(sendReply).toHaveBeenLastCalledWith({ attachment_id: 41, caption: 'تعليق' })
    expect(state.draft.value).toBe('')
    unmount()
  })

  it('takes no caption on audio and keeps a file caption within 1024 characters', async () => {
    const { state, sendReply } = mountComposer('2026-10-28T20:00:00Z')
    await state.onFilePicked(file('note.ogg', 'audio/ogg', 2048))
    expect(state.captionAllowed.value).toBe(false)
    state.draft.value = 'تعليق'
    await state.submit()
    expect(sendReply).toHaveBeenLastCalledWith({ attachment_id: 41 })
    await state.onFilePicked(file('plan.pdf', 'application/pdf', 2048))
    expect(state.captionAllowed.value).toBe(true)
    state.draft.value = 'ت'.repeat(INBOX_CAPTION_MAX + 1)
    expect(state.captionTooLong.value).toBe(true)
    expect(state.canSend.value).toBe(false)
    state.draft.value = 'ت'.repeat(INBOX_CAPTION_MAX)
    expect(state.canSend.value).toBe(true)
  })

  it('does not quote a message when a template is sent', async () => {
    const { state, props, sendReply, choose } = mountComposer(null)
    props.replyTo = { id: 4, preview: 'سؤال' }
    expect(state.quoted.value).toBeNull()
    choose()
    await Vue.nextTick()
    state.params.value = ['فهد']
    await state.submit()
    expect(sendReply).toHaveBeenCalledWith({ template_id: 7, params: ['فهد'] })
  })

  describe('template inputs', () => {
    const FULL = {
      ...TEMPLATE,
      header: { type: 'text', text: 'طلب {{1}}', example: 'x' },
      buttons: [{ type: 'quick_reply', text: 'نعم' }, { type: 'url', text: 'تتبع', url: 'https://example.test/{{1}}', example: 'https://example.test/1' }, { type: 'copy_code', example: 'SAVE' }],
    }
    const pick = async (choose: () => void) => {
      choose()
      await Vue.nextTick()
    }

    it('asks for the header value and one value per dynamic button, and sends them by position', async () => {
      const { state, sendReply, choose } = mountComposer(null, new Map(), FULL)
      await pick(choose)
      expect(state.headerNeeds.value).toEqual({ kind: 'text' })
      expect(state.buttonInputs.value.map((button: { index: number }) => button.index)).toEqual([1, 2])
      state.params.value = ['فهد']
      expect(state.canSend.value).toBe(false)
      state.headerParam.value = 'A-1'
      state.buttonValues.value = ['4521', '']
      expect(state.canSend.value).toBe(false)
      state.buttonValues.value = ['4521', 'SAVE10']
      expect(state.canSend.value).toBe(true)
      await state.submit()
      expect(sendReply).toHaveBeenCalledWith({ template_id: 7, params: ['فهد'], header_param: 'A-1', button_params: [{ index: 1, value: '4521' }, { index: 2, value: 'SAVE10' }] })
      expect(state.headerParam.value).toBe('')
      expect(state.buttonValues.value).toEqual([])
    })

    it('keeps header and button values as a draft', async () => {
      const first = mountComposer(null, new Map(), FULL)
      await pick(first.choose)
      first.state.headerParam.value = 'A-1'
      first.state.buttonValues.value = ['4521', 'SAVE10']
      await Vue.nextTick()
      expect(first.inboxDrafts.get(3, 5)).toMatchObject({ headerParam: 'A-1', buttonParams: ['4521', 'SAVE10'] })
      const reopened = mountComposer(null, first.store, FULL)
      expect(reopened.state.headerParam.value).toBe('A-1')
      expect(reopened.state.buttonValues.value).toEqual(['4521', 'SAVE10'])
    })

    const MEDIA = { ...TEMPLATE, header: { type: 'image', example_attachment: null } }

    it('uploads the header file of the conversation and sends its id', async () => {
      const { state, sendReply, uploadInboxFile, choose } = mountComposer(null, new Map(), MEDIA)
      await pick(choose)
      state.params.value = ['فهد']
      expect(state.canSend.value).toBe(false)
      await state.onHeaderPicked({ target: { files: [{ name: 'a.png', type: 'image/png', size: 2048 }], value: 'a' } } as unknown as Event)
      expect(uploadInboxFile).toHaveBeenCalledWith(expect.objectContaining({ name: 'a.png' }))
      expect(state.canSend.value).toBe(true)
      expect(state.previewParts.value.header).toEqual({ kind: 'media', media: 'image', name: 'a.png' })
      await state.submit()
      expect(sendReply).toHaveBeenCalledWith({ template_id: 7, params: ['فهد'], header_attachment_id: 41 })
      expect(state.headerUpload.value).toBeNull()
    })

    it('refuses a header file of the wrong kind or over the limit before uploading', async () => {
      const { state, uploadInboxFile, choose } = mountComposer(null, new Map(), MEDIA)
      await pick(choose)
      const input = (name: string, type: string, size: number) => ({ target: { files: [{ name, type, size }], value: 'a' } }) as unknown as Event
      await state.onHeaderPicked(input('a.pdf', 'application/pdf', 100))
      expect(state.headerError.value).toBe('inbox.composer.headerWrongType.image')
      await state.onHeaderPicked(input('big.png', 'image/png', 6 * 1048576))
      expect(state.headerError.value).toBe('inbox.composer.upload.tooLarge')
      expect(uploadInboxFile).not.toHaveBeenCalled()
      expect(state.headerUpload.value).toBeNull()
    })

    it('waits for the header upload to finish', async () => {
      const { state, uploadInboxFile, choose } = mountComposer(null, new Map(), MEDIA)
      await pick(choose)
      state.params.value = ['فهد']
      let finish: (value: unknown) => void = () => {}
      uploadInboxFile.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }) as never)
      const picking = state.onHeaderPicked({ target: { files: [{ name: 'a.png', type: 'image/png', size: 10 }], value: 'a' } } as unknown as Event)
      expect(state.headerUploading.value).toBe(true)
      expect(state.canSend.value).toBe(false)
      finish({ id: 5, name: 'a.png', mimetype: 'image/png', size: 10 })
      await picking
      expect(state.canSend.value).toBe(true)
    })

    it('sends a location header once valid coordinates are entered', async () => {
      const place = { ...TEMPLATE, header: { type: 'location' } }
      const { state, sendReply, choose } = mountComposer(null, new Map(), place)
      await pick(choose)
      state.params.value = ['فهد']
      expect(state.canSend.value).toBe(false)
      state.headerLocation.value = { ...emptyLocationDraft(), latitude: '24.7', longitude: '46.6' }
      expect(state.canSend.value).toBe(true)
      await state.submit()
      expect(sendReply).toHaveBeenCalledWith(expect.objectContaining({ header_location: { latitude: 24.7, longitude: 46.6, name: null, address: null } }))
    })

    it('asks an authentication template for its code only', async () => {
      const auth = { ...TEMPLATE, category: 'authentication', otp_button_text: 'نسخ' }
      const { state, sendReply, choose } = mountComposer(null, new Map(), auth)
      await pick(choose)
      expect(state.buttonInputs.value).toEqual([])
      state.params.value = ['918273']
      expect(state.canSend.value).toBe(true)
      expect(state.previewParts.value.buttons).toEqual([{ type: 'copy_code', text: 'نسخ' }])
      await state.submit()
      expect(sendReply).toHaveBeenCalledWith({ template_id: 7, params: ['918273'] })
    })

    it('does not offer a template LiwanOS cannot fill', () => {
      const { state } = mountComposer(null)
      expect(state.isSendableTemplate({ ...TEMPLATE, supported: false })).toBe(false)
      expect(state.isSendableTemplate(TEMPLATE)).toBe(true)
    })

    it('starts every input empty when the template is deselected and chosen again', async () => {
      const { state, choose, unchoose } = mountComposer(null, new Map(), FULL)
      await pick(choose)
      state.params.value = ['فهد']
      state.headerParam.value = 'A-1'
      state.buttonValues.value = ['1', '2']
      unchoose()
      await Vue.nextTick()
      expect(state.headerParam.value).toBe('')
      choose()
      await Vue.nextTick()
      expect(state.params.value).toEqual([''])
      expect(state.buttonValues.value).toEqual(['', ''])
    })
  })

  describe('with no approved template', () => {
    it('offers a templates manager the page that creates one for this conversation channel', () => {
      const { state } = mountComposer('2026-10-28T20:00:00Z', undefined, undefined, 'whatsapp', ['inbox.templates.manage'])
      expect(state.canCreateTemplate.value).toBe(true)
      expect(state.newTemplatePath.value).toBe('/inbox/templates/channels/1/new')
    })

    it('only tells anyone else to ask a manager, as the create page needs the templates capability', () => {
      expect(mountComposer('2026-10-28T20:00:00Z').state.canCreateTemplate.value).toBe(false)
      expect(mountComposer('2026-10-28T20:00:00Z', undefined, undefined, 'whatsapp', ['inbox.channels.manage']).state.canCreateTemplate.value).toBe(false)
    })
  })
})

describe('InboxComposer on a channel whose kind is off', () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW) })
  afterEach(() => vi.useRealTimers())
  const kinds = Object.keys(CHANNEL_KIND_FEATURE) as Array<'whatsapp' | 'tiktok'>
  const off = (kind: 'whatsapp' | 'tiktok') => mountComposer('2026-10-28T20:00:00Z', new Map(), TEMPLATE, kind, [], undefined, false)

  it.each(kinds)('sends a note and never a reply on %s', async (kind) => {
    const { state, sendNote, sendReply, unmount } = off(kind)
    expect(state.mode.value).toBe('note')
    state.draft.value = 'ملاحظة'
    await state.submit()
    expect(sendNote).toHaveBeenCalledWith({ body: 'ملاحظة' })
    state.toggleMode()
    expect(state.mode.value).toBe('note')
    expect(sendReply).not.toHaveBeenCalled()
    unmount()
  })

  it.each(kinds)('turns to the notice, keeping the text, when a %s reply is refused for the kind', async (kind) => {
    const { state, sendReply, toast, refresh, unmount } = mountComposer('2026-10-28T20:00:00Z', new Map(), TEMPLATE, kind)
    sendReply.mockRejectedValueOnce(new ApiError(403, 'feature_not_included', 'refused', undefined, { feature: CHANNEL_KIND_FEATURE[kind] }))
    state.draft.value = 'مرحبا'
    await state.submit()
    expect(refresh).toHaveBeenCalledOnce()
    expect(state.channelOff.value).toBe(true)
    expect(state.mode.value).toBe('note')
    expect(toast).not.toHaveBeenCalled()
    state.chosenMode.value = 'reply'
    expect(state.mode.value).toBe('note')
    unmount()
  })

  it('keeps the generic error for another refusal', async () => {
    const { state, sendReply, toast, unmount } = mountComposer('2026-10-28T20:00:00Z')
    sendReply.mockRejectedValueOnce(new ApiError(403, 'feature_not_included', 'refused', undefined, { feature: 'inbox.catalog' }))
    state.draft.value = 'مرحبا'
    await state.submit()
    expect(state.channelOff.value).toBe(false)
    expect(toast).toHaveBeenCalled()
    unmount()
  })
})
