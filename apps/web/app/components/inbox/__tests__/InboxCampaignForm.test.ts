import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import type { InboxCampaign, InboxTemplate } from '@liwan/contracts'
import * as params from '../../../composables/inbox/inboxCampaignParams'
import { mountScript, renderTemplate } from './scriptHarness'

const filename = new URL('../campaigns/InboxCampaignForm.vue', import.meta.url).pathname
const template = (id: number, rest: Partial<InboxTemplate> = {}): InboxTemplate => ({
  id, name: `t${id}`, language: 'ar', category: 'marketing', status: 'approved', status_reason: null, quality: 'green', header: null, body: 'مرحبًا {{1}} {{2}}', body_examples: ['a', 'b'],
  footer: null, buttons: [], add_security_recommendation: false, code_expiration_minutes: null, otp_button_text: null, param_count: 2, editable: true, supported: true, ...rest,
})
const TEMPLATES = [template(1), template(2, { param_count: 0, body: 'عرض' }), template(3, { category: 'authentication' }), template(4, { param_count: 0, body: 'x', header: { type: 'image', example_attachment: null } })]
const STORED = {
  id: 7, name: 'عروض', state: 'draft', channel: { id: 1, name: 'ق' }, template: { id: 1, name: 't1', language: 'ar', category: 'marketing' }, audience: { id: 2, name: 'ج' },
  params: [{ location: 'body', position: 1, source: 'contact_first_name', value: null }, { location: 'body', position: 2, source: 'static', value: 'الخميس' }],
  header_attachment: null, scheduled_at: null, send_within_hours: false, daily_cap: 25,
} as unknown as InboxCampaign

// The component script is compiled and run against stubbed composables, as the other component tests do.
function mountForm(
  props: { campaign?: InboxCampaign; activeStep?: 'basics' | 'content' | 'schedule' } = {},
  dailyCap = 100,
  channels = [{ id: 1, name: 'ق', state: 'connected' }],
  saveImpl?: () => Promise<unknown>,
) {
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'inbox-campaign-form' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const save = vi.fn(saveImpl ?? (async (_input: { id?: number; body: unknown }) => ({ ...STORED, id: 9 })))
  const previewCalls: unknown[] = []
  const emitted: Array<[string, unknown]> = []
  const exposed: Record<string, unknown> = {}
  const bindings = {
    _defineComponent: Vue.defineComponent, _unref: Vue.unref, ref: Vue.ref, reactive: Vue.reactive, computed: Vue.computed, watch: Vue.watch,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true), useToast: () => ({ add: vi.fn() }),
    refDebounced: <T>(source: Vue.Ref<T>) => source,
    ...params, InboxTemplatePicker: {}, InboxTemplatePreview: {}, InboxCampaignContactPicker: {}, InboxCampaignParamsMapper: {}, HEADER_MEDIA_ACCEPT: {}, inboxUploadProblem: () => null,
    useSaveInboxCampaign: () => ({ mutateAsync: save, isPending: Vue.ref(false) }),
    useUploadInboxCampaignHeader: () => ({ mutateAsync: vi.fn(async () => ({ id: 55, name: 'new.jpg' })) }),
    useInboxCampaignChannels: () => ({ data: Vue.ref({ items: channels, total: channels.length }) }),
    useInboxAudienceChoices: () => ({ data: Vue.ref({ items: [{ id: 2, name: 'ج', reachable_count: 5, contact_count: 8 }], total: 1 }) }),
    useInboxCampaignSettings: () => ({ data: Vue.ref({ default_daily_cap: dailyCap }) }),
    useInboxChannelSending: () => ({ data: Vue.ref(null) }),
    useInboxCampaignPreview: (request: Vue.Ref<unknown>) => { Vue.watchEffect(() => previewCalls.push(request.value)); return { data: Vue.ref(null), isFetching: Vue.ref(false) } },
  }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const reactiveProps = Vue.reactive({ backTo: '/back', ...props })
  const state = Vue.proxyRefs(Vue.effectScope().run(() => component.setup(reactiveProps, {
    expose: (value?: Record<string, unknown>) => { if (value) Object.assign(exposed, value) },
    emit: (name: string, value: unknown) => { emitted.push([name, value]) },
  })))
  // The picker hands the chosen template to the form; with no render here the test does the same.
  const choose = (id: number) => { state.draft.templateId = id; state.selected = TEMPLATES.find(item => item.id === id) ?? null }
  return { state, props: reactiveProps, exposed, save, previewCalls, emitted, choose }
}

describe('InboxCampaignForm', () => {
  it('starts a new campaign from the company\'s default daily cap', () => {
    expect(mountForm({}, 100).state.draft.dailyCap).toBe(100)
  })

  it('shows one mapper row per placeholder of the chosen template, and follows a change of template', async () => {
    const { state, choose } = mountForm()
    state.draft.channelId = 1
    choose(1)
    await Vue.nextTick()
    expect(state.draft.rows.map((row: { location: string; position: number }) => `${row.location}:${row.position}`)).toEqual(['body:1', 'body:2'])
    state.draft.rows[0].value = 'نص'
    choose(2)
    await Vue.nextTick()
    expect(state.draft.rows).toEqual([])
    expect(state.mediaKind).toBeNull()
    choose(4)
    await Vue.nextTick()
    expect(state.mediaKind).toBe('image')
  })

  it('asks the server to render the preview with only the placeholders that have a value, for the chosen sample contact', async () => {
    const { state, previewCalls, choose } = mountForm()
    state.draft.channelId = 1
    choose(1)
    await Vue.nextTick()
    state.draft.rows[0].source = 'contact_name'
    state.draft.rows[1].value = ''
    state.sampleContactId = 5
    await Vue.nextTick()
    expect(previewCalls.at(-1)).toEqual({ template_id: 1, params: [{ location: 'body', position: 1, source: 'contact_name', value: null }], contact_id: 5 })
  })

  it('sends nothing and shows what is missing until the campaign is complete', async () => {
    const { state, save } = mountForm()
    await state.submit()
    expect(save).not.toHaveBeenCalled()
    expect(state.nameError).toBe('inbox.settings.requiredName')
    expect(state.channelError).toBe('inbox.campaigns.form.channelRequired')
    expect(state.audienceError).toBe('inbox.campaigns.form.audienceRequired')
  })

  it('creates the campaign with the mapped params and emits it', async () => {
    const { state, save, emitted, choose } = mountForm()
    Object.assign(state.draft, { name: 'عرض', channelId: 1, audienceId: 2 })
    choose(1)
    await Vue.nextTick()
    state.draft.rows[0].source = 'contact_first_name'
    state.draft.rows[1].value = 'الخميس'
    await state.submit()
    expect(save).toHaveBeenCalledWith({
      id: undefined,
      body: expect.objectContaining({
        name: 'عرض', channel_id: 1, template_id: 1, audience_id: 2, scheduled_at: null,
        params: [{ location: 'body', position: 1, source: 'contact_first_name', value: null }, { location: 'body', position: 2, source: 'static', value: 'الخميس' }],
      }),
    })
    expect(emitted).toEqual([['saved', expect.objectContaining({ id: 9 })]])
  })

  it('refuses a media template until its header file is uploaded', async () => {
    const { state, save, choose } = mountForm()
    Object.assign(state.draft, { name: 'صورة', channelId: 1, audienceId: 2 })
    choose(4)
    await Vue.nextTick()
    await state.submit()
    expect(save).not.toHaveBeenCalled()
    expect(state.headerError).toBe('inbox.campaigns.form.headerRequired')
  })

  it('keeps a stored campaign\'s mapping and is not dirty until something changes', async () => {
    const { state, choose } = mountForm({ campaign: STORED })
    choose(1) // the picker reads the stored template by id and hands it to the form
    await Vue.nextTick()
    expect(state.draft.rows.map((row: { source: string; value: string }) => [row.source, row.value])).toEqual([['contact_first_name', ''], ['static', 'الخميس']])
    expect(state.dirty).toBe(false)
    state.draft.name = 'اسم آخر'
    expect(state.dirty).toBe(true)
  })

  it('offers connected channels only, and keeps the stored channel of a campaign whose channel was disabled', () => {
    const channels = [{ id: 1, name: 'ق', state: 'disabled' }, { id: 2, name: 'متصلة', state: 'connected' }, { id: 3, name: 'خطأ', state: 'error' }]
    expect(mountForm({}, 100, channels).state.channelItems).toEqual([{ value: 2, label: 'متصلة' }])
    const { state } = mountForm({ campaign: { ...STORED, state: 'paused' } }, 100, channels)
    expect(state.channelItems).toEqual([{ value: 1, label: 'ق' }, { value: 2, label: 'متصلة' }])
    expect(state.draft.channelId).toBe(1)
  })

  it('lets a paused campaign change only its name, daily cap and working-hours rule', async () => {
    const { state, save } = mountForm({ campaign: { ...STORED, state: 'paused' } })
    await Vue.nextTick()
    expect(state.locked).toBe(true)
    state.draft.name = 'اسم جديد'
    state.draft.dailyCap = 10
    await state.submit()
    expect(save).toHaveBeenCalledWith({ id: 7, body: { name: 'اسم جديد', send_within_hours: false, daily_cap: 10 } })
  })

  describe('paused campaign and its header file', () => {
    const paused = (pause_reason: InboxCampaign['pause_reason']): InboxCampaign => ({
      ...STORED, state: 'paused', pause_reason, header_attachment: { id: 41, name: 'old.jpg' },
    } as unknown as InboxCampaign)
    const pickFile = { target: { files: [{ name: 'new.jpg' }], value: '' } }

    async function open(campaign: InboxCampaign) {
      const form = mountForm({ campaign })
      form.choose(4)
      await Vue.nextTick()
      const markup = await renderTemplate(new URL('../campaigns/InboxCampaignForm.vue', import.meta.url), form.state, { campaign, backTo: '/back' })
      const alert = markup.match(/<UAlert[^>]*data-testid="inbox-campaign-limited"[^>]*>/)?.[0] ?? ''
      return { ...form, alert, field: markup.match(/<SharedFileField[^>]*>/)?.[0] ?? '' }
    }

    it('opens the header field in a header_media pause and sends the newly picked file', async () => {
      const { state, save, field, alert } = await open(paused('header_media'))
      expect(alert).toContain('title="inbox.campaigns.form.limitedHeaderMedia"')
      expect(field).not.toBe('')
      expect(field).not.toContain('disabled')
      await state.onHeaderPicked(pickFile)
      expect(state.dirty).toBe(true)
      await state.submit()
      expect(save).toHaveBeenCalledWith({ id: 7, body: { name: 'عروض', send_within_hours: false, daily_cap: 25, header_attachment_id: 55 } })
    })

    it('keeps the header field disabled and sends no file in another pause', async () => {
      const { state, save, field, alert } = await open(paused('manual'))
      expect(alert).toContain('title="inbox.campaigns.form.limited"')
      expect(field).toContain('disabled')
      state.draft.headerAttachmentId = 55
      await state.submit()
      expect(save).toHaveBeenCalledWith({ id: 7, body: { name: 'عروض', send_within_hours: false, daily_cap: 25 } })
    })

    it('sends nothing for the file when the user did not pick one', async () => {
      const { state, save } = await open(paused('header_media'))
      await state.submit()
      expect(save).toHaveBeenCalledWith({ id: 7, body: { name: 'عروض', send_within_hours: false, daily_cap: 25 } })
    })

    it('leaves a draft as it was: the field is open and the stored file is part of the write', async () => {
      const { state, save, field } = await open({ ...paused(null), state: 'draft', template: { id: 4 }, params: [] } as unknown as InboxCampaign)
      expect(field).not.toContain('disabled')
      await state.submit()
      expect(save).toHaveBeenCalledWith({ id: 7, body: expect.objectContaining({ template_id: 4, header_attachment_id: 41 }) })
    })
  })

  it.each([
    ['paused', 'header_media', 'inbox.campaigns.editHintHeaderMedia'],
    ['paused', 'manual', 'inbox.campaigns.editHint'],
    ['draft', null, 'inbox.campaigns.editHint'],
  ])('describes the edit section of a %s campaign (%s) on its page', async (state, pause_reason, key) => {
    const page = new URL('../../../pages/inbox/campaigns/[campaignId].vue', import.meta.url)
    const campaign = { ...STORED, state, pause_reason, can_edit: true }
    const mutation = () => ({ mutate: vi.fn(), isPending: Vue.ref(false) })
    const mounted = mountScript(page, {
      useRoute: () => ({ params: { campaignId: '7' }, query: {} }), safeReturnTo: () => '/back', statusTag: () => ({}),
      useInboxCampaign: () => ({ data: Vue.ref(campaign), isPending: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      useInboxCampaignAction: mutation, useDeleteInboxCampaign: mutation, useInboxWhatsAppWritable: () => Vue.ref(true),
      CAMPAIGN_STATE_TONE: {}, CONFIRMED_ACTIONS: [], InboxChannelOffNotice: {}, InboxChannelSending: {}, InboxCampaignActions: {},
      InboxCampaignForm: {}, InboxCampaignRecipients: {}, InboxCampaignStats: {}, InboxCampaignTestSend: {},
    }, {})
    const markup = await renderTemplate(page, mounted.state, {})
    expect(markup.match(/<SharedRecordSection[^>]*>/)?.[0]).toContain(`description="${key}"`)
    mounted.stop()
  })

  describe('stepped mode', () => {
    const stepTag = (markup: string, step: 'basics' | 'content' | 'schedule') =>
      markup.match(new RegExp(`<div[^>]*data-testid="inbox-campaign-step-${step}"[^>]*>`))?.[0] ?? ''

    it('shows only the active step via v-show and keeps full-page mode unchanged when activeStep is omitted', async () => {
      for (const activeStep of ['basics', 'content', 'schedule'] as const) {
        const { state } = mountForm({ activeStep })
        const markup = await renderTemplate(new URL('../campaigns/InboxCampaignForm.vue', import.meta.url), state, { backTo: '/back', activeStep })

        for (const step of ['basics', 'content', 'schedule'] as const) {
          const tag = stepTag(markup, step)
          expect(tag, `${activeStep} -> ${step}`).toContain(`data-testid="inbox-campaign-step-${step}"`)
          if (step === activeStep) expect(tag, `${activeStep} -> ${step}`).not.toContain('display:none')
          else expect(tag, `${activeStep} -> ${step}`).toContain('display:none')
        }

        expect(markup).toContain('<SharedFormActions')
        if (activeStep === 'basics') {
          expect(markup).toContain('data-testid="inbox-campaign-cancel"')
          expect(markup).not.toContain('data-testid="inbox-campaign-prev"')
          expect(markup).toContain('data-testid="inbox-campaign-next"')
          expect(markup).not.toContain('data-testid="inbox-campaign-submit"')
        } else if (activeStep === 'content') {
          expect(markup).toContain('data-testid="inbox-campaign-prev"')
          expect(markup).toContain('data-testid="inbox-campaign-next"')
          expect(markup).not.toContain('data-testid="inbox-campaign-submit"')
        } else {
          expect(markup).toContain('data-testid="inbox-campaign-prev"')
          expect(markup).not.toContain('data-testid="inbox-campaign-next"')
          expect(markup).toContain('data-testid="inbox-campaign-submit"')
        }
      }

      const { state } = mountForm({ campaign: STORED })
      const fullMarkup = await renderTemplate(new URL('../campaigns/InboxCampaignForm.vue', import.meta.url), state, { campaign: STORED, backTo: '/back' })
      for (const step of ['basics', 'content', 'schedule'] as const) {
        expect(stepTag(fullMarkup, step)).not.toContain('display:none')
      }
      expect(fullMarkup).not.toContain('<SharedFormActions')
      expect(fullMarkup).not.toContain('data-testid="inbox-campaign-next"')
      expect(fullMarkup).toContain('data-testid="inbox-campaign-submit"')
    })

    it('validates basics independently without tripping content or schedule errors', () => {
      const { state, choose } = mountForm({ activeStep: 'basics' })
      state.draft.scheduleMode = 'at'
      expect(state.validateStep('basics')).toBe(false)
      expect(state.nameError).toBe('inbox.settings.requiredName')
      expect(state.channelError).toBe('inbox.campaigns.form.channelRequired')
      expect(state.audienceError).toBe('inbox.campaigns.form.audienceRequired')
      expect(state.scheduleError).toBeUndefined()
      expect(state.headerError).toBeUndefined()

      Object.assign(state.draft, { name: 'حملة', channelId: 1, audienceId: 2 })
      expect(state.validateStep('basics')).toBe(false)
      expect(state.templateError).toBe('inbox.campaigns.form.templateRequired')

      choose(2)
      expect(state.validateStep('basics')).toBe(true)
    })

    it('validates content step for required placeholders and media header', async () => {
      const { state, choose } = mountForm({ activeStep: 'content' })
      choose(1)
      await Vue.nextTick()
      expect(state.validateStep('content')).toBe(false)
      state.draft.rows[0].value = 'أحمد'
      state.draft.rows[1].value = 'الأحد'
      expect(state.validateStep('content')).toBe(true)

      choose(4)
      await Vue.nextTick()
      expect(state.validateStep('content')).toBe(false)
      expect(state.headerError).toBe('inbox.campaigns.form.headerRequired')
      state.draft.headerAttachmentId = 99
      expect(state.validateStep('content')).toBe(true)
    })

    it('advances via next on steps 1-2, validates earlier steps on schedule, and submits on schedule', async () => {
      const { state, props, save, emitted, choose } = mountForm({ activeStep: 'basics' })
      Object.assign(state.draft, { name: 'حملة', channelId: 1, audienceId: 2 })
      choose(2)
      await Vue.nextTick()

      await state.onFormSubmit()
      expect(save).not.toHaveBeenCalled()
      expect(emitted).toEqual([['next', undefined]])

      props.activeStep = 'content'
      await state.onFormSubmit()
      expect(save).not.toHaveBeenCalled()
      expect(emitted).toEqual([['next', undefined], ['next', undefined]])

      props.activeStep = 'schedule'
      await state.onFormSubmit()
      expect(save).toHaveBeenCalledOnce()
      expect(emitted).toContainEqual(['saved', expect.objectContaining({ id: 9 })])
    })

    it('emits error-step for mapped server fields and renders unmapped errors outside v-show blocks', async () => {
      const basicsRefusal = Object.assign(new Error('القناة غير متاحة'), { field: 'channel_id' })
      const basicsCase = mountForm({ activeStep: 'schedule' }, 100, [{ id: 1, name: 'ق', state: 'connected' }], async () => { throw basicsRefusal })
      Object.assign(basicsCase.state.draft, { name: 'حملة', channelId: 1, audienceId: 2 })
      basicsCase.choose(2)
      await Vue.nextTick()
      await basicsCase.state.submit()
      expect(basicsCase.emitted).toEqual([['error-step', 'basics']])

      const contentRefusal = Object.assign(new Error('المتغيرات ناقصة'), { field: 'params' })
      const contentCase = mountForm({ activeStep: 'schedule' }, 100, [{ id: 1, name: 'ق', state: 'connected' }], async () => { throw contentRefusal })
      Object.assign(contentCase.state.draft, { name: 'حملة', channelId: 1, audienceId: 2 })
      contentCase.choose(2)
      await Vue.nextTick()
      await contentCase.state.submit()
      expect(contentCase.emitted).toEqual([['error-step', 'content']])

      const genericCase = mountForm({ activeStep: 'schedule' }, 100, [{ id: 1, name: 'ق', state: 'connected' }], async () => { throw new Error('تعذر الحفظ') })
      Object.assign(genericCase.state.draft, { name: 'حملة', channelId: 1, audienceId: 2 })
      genericCase.choose(2)
      await Vue.nextTick()
      await genericCase.state.submit()
      expect(genericCase.emitted).toEqual([])
      expect(genericCase.state.generalServerError).toBe('تعذر الحفظ')
      const markup = await renderTemplate(new URL('../campaigns/InboxCampaignForm.vue', import.meta.url), genericCase.state, { backTo: '/back', activeStep: 'basics' })
      expect(markup).toContain('data-testid="inbox-campaign-error"')
      expect(markup.indexOf('data-testid="inbox-campaign-error"')).toBeLessThan(markup.indexOf('data-testid="inbox-campaign-step-basics"'))
    })
  })
})
