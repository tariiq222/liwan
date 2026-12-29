import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import type { InboxFlow, InboxRule } from '@liwan/contracts'
import * as helpers from '../../../composables/inbox/inboxAutomation'
import { PRIORITIES } from '../../../composables/inbox/inboxPresentation'
import { renderTemplate } from './scriptHarness'

const filename = new URL('../InboxRuleForm.vue', import.meta.url).pathname
const STORED: InboxRule = {
  id: 4, company_id: 1, sequence: 10, channel: null, flow: null, name: 'حجز', active: true, match_kind: 'contains', keywords: ['حجز'], option_id: null,
  flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true,
  reply: { body: 'تفضل' }, resolve: false, department: null, assignee: null, tags: [], priority: null,
}
const SAMPLE_FLOW: Pick<InboxFlow, 'id' | 'name' | 'screens'> = {
  id: 9, name: 'طلب موعد',
  screens: [{
    id: 1, key: 'SCREEN_A', title: 'تفاصيل', footer_label: 'إرسال',
    fields: [
      { id: 1, kind: 'heading', text: 'مرحبًا' },
      { id: 2, kind: 'dropdown', key: 'service', label: 'نوع الخدمة', required: true, sensitive: false, options: [{ key: 'o1', title: 'كشف', description: null }, { key: 'o2', title: 'متابعة', description: null }] },
      { id: 3, kind: 'opt_in', key: 'consent', label: 'أوافق على التواصل', required: false },
    ],
  }],
}

type FormChannel = { id: number; name: string; kind?: 'whatsapp' | 'tiktok'; provider?: 'twilio'; has_meta?: boolean }

// The component script is compiled and run against stubbed composables, as the other component tests do.
function mountForm(
  props: { rule?: InboxRule; activeStep?: 'when' | 'then' | 'after' } = {},
  saveImpl?: () => Promise<unknown>,
  flowsById: Record<number, Pick<InboxFlow, 'id' | 'name' | 'screens'>> = { 9: SAMPLE_FLOW },
  channels: FormChannel[] | Vue.Ref<{ items: FormChannel[]; total: number } | undefined> = [],
  flowsOn = true,
  teamOn = true,
) {
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'inbox-rule-form' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const save = vi.fn(saveImpl ?? (async (_input: { id?: number; body: unknown }) => ({ ...STORED, id: 9 })))
  const toast = vi.fn()
  const emitted: Array<[string, unknown]> = []
  const exposed: Record<string, unknown> = {}
  const list = (items: unknown[] = []) => ({ data: Vue.ref({ items, total: items.length }) })
  const bindings = {
    _defineComponent: Vue.defineComponent, _unref: Vue.unref, ref: Vue.ref, reactive: Vue.reactive, computed: Vue.computed, watch: Vue.watch,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true), useToast: () => ({ add: toast }),
    ...helpers, PRIORITIES, InboxAutoContentEditor: {}, InboxFlowPicker: {},
    useSaveInboxRule: () => ({ mutateAsync: save, isPending: Vue.ref(false) }),
    useInboxCatalogEnabled: () => Vue.ref(true), useInboxFlowsEnabled: () => Vue.ref(flowsOn), useInboxTeamWritable: () => Vue.ref(teamOn), useInboxTeamEnabled: () => Vue.ref(teamOn),
    useInboxFlow: (id: Vue.MaybeRefOrGetter<number | null>) => ({
      data: Vue.computed(() => {
        const value = Vue.toValue(id)
        return value ? flowsById[value] ?? null : null
      }),
    }),
    useInboxAutomationChannels: () => Array.isArray(channels) ? list(channels) : { data: channels }, useInboxDepartments: () => list(), useInboxTags: () => list(), useInboxAgents: () => list(),
  }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const reactiveProps = Vue.reactive({ backTo: '/back', ...props })
  const state = Vue.proxyRefs(Vue.effectScope().run(() => component.setup(reactiveProps, {
    expose: (value?: Record<string, unknown>) => { if (value) Object.assign(exposed, value) },
    emit: (name: string, value: unknown) => { emitted.push([name, value]) },
  })))
  return { state, props: reactiveProps, exposed, save, toast, emitted }
}

describe('InboxRuleForm', () => {
  it('validates TikTok rule replies using TikTok card limits and omits WhatsApp-only matches', async () => {
    const { state, save } = mountForm({}, undefined, {}, [{ id: 8, name: 'TikTok', kind: 'tiktok' }])
    state.draft.matchKind = 'order'
    state.draft.channelId = 8
    expect(state.draft.matchKind).toBe('contains')
    state.draft.name = 'TikTok reply'
    state.draft.keywords = ['hello']
    state.draft.reply.mode = 'interactive'
    state.draft.reply.interactive.body = 'a'.repeat(41)
    state.draft.reply.interactive.buttons = ['OK']
    expect(state.matchItems.map((item: { value: string }) => item.value)).not.toContain('flow')
    expect(state.matchItems.map((item: { value: string }) => item.value)).not.toContain('order')
    await state.submit()
    expect(save).not.toHaveBeenCalled()
    state.draft.reply.interactive.body = 'hello'
    await state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ body: expect.objectContaining({ channel_id: 8 }) }))
  })

  it('fits a stored TikTok rule once its channel kind loads, without marking the untouched form changed', () => {
    const loaded = Vue.ref<{ items: FormChannel[]; total: number }>()
    const commerce = { type: 'catalog_message' as const, body: 'منتجاتنا', footer: null, thumbnail_product_retailer_id: null }
    const rule: InboxRule = { ...STORED, channel: { id: 8, name: 'TikTok' }, match_kind: 'order', keywords: [], reply: { commerce } }
    const { state } = mountForm({ rule }, undefined, {}, loaded)
    expect(state.draft.matchKind).toBe('order')
    loaded.value = { items: [{ id: 8, name: 'TikTok', kind: 'tiktok' }], total: 1 }
    expect(state.matchItems.map((item: { value: string }) => item.value)).toContain(state.draft.matchKind)
    expect(state.draft.matchKind).toBe('contains')
    expect(state.draft.reply.mode).toBe('text')
    expect(state.productReplyDropped).toBe(true)
    expect(state.dirty).toBe(false)
    state.draft.reply.body = 'مرحبًا'
    expect(state.productReplyDropped).toBe(false)
    expect(state.dirty).toBe(true)
  })

  it('keeps an edit made before the channel kind loads marked as a change', () => {
    const loaded = Vue.ref<{ items: FormChannel[]; total: number }>()
    const rule: InboxRule = { ...STORED, channel: { id: 8, name: 'TikTok' }, match_kind: 'order', keywords: [] }
    const { state } = mountForm({ rule }, undefined, {}, loaded)
    state.draft.name = 'اسم جديد'
    loaded.value = { items: [{ id: 8, name: 'TikTok', kind: 'tiktok' }], total: 1 }
    expect(state.draft.matchKind).toBe('contains')
    expect(state.dirty).toBe(true)
  })

  it('leaves the cart match and product reply of a stored WhatsApp rule alone', () => {
    const commerce = { type: 'catalog_message' as const, body: 'منتجاتنا', footer: null, thumbnail_product_retailer_id: null }
    const rule: InboxRule = { ...STORED, channel: { id: 2, name: 'واتساب' }, match_kind: 'order', keywords: [], reply: { commerce } }
    const { state } = mountForm({ rule }, undefined, {}, [{ id: 2, name: 'واتساب', kind: 'whatsapp' }])
    expect([state.draft.matchKind, state.draft.reply.mode, state.productReplyDropped, state.dirty]).toEqual(['order', 'commerce', false, false])
  })

  it('sends nothing and shows what is missing until the rule is complete', async () => {
    const { state, save } = mountForm()
    expect(state.nameError).toBeUndefined()
    await state.submit()
    expect(save).not.toHaveBeenCalled()
    expect(state.nameError).toBe('inbox.settings.requiredName')
    expect(state.matchError).toBe('inbox.automation.rules.keywordsRequired')
  })

  it('creates a keyword rule with a text reply and emits it', async () => {
    const { state, save, emitted } = mountForm()
    state.draft.name = 'أسعار'
    state.draft.keywords = ['سعر']
    state.draft.reply.body = 'الأسعار في القائمة'
    await state.submit()
    expect(save).toHaveBeenCalledWith({ id: undefined, body: expect.objectContaining({ name: 'أسعار', match_kind: 'contains', keywords: ['سعر'], reply: { body: 'الأسعار في القائمة' }, channel_id: null }) })
    expect(emitted).toEqual([['saved', expect.objectContaining({ id: 9 })]])
  })

  it.each([undefined, STORED])('saves a global Meta-company rule even when a Twilio branch is visible', async (rule) => {
    const { state, save } = mountForm({ rule }, undefined, {}, [
      { id: 3, name: 'Meta company channel' },
      { id: 5, name: 'Twilio branch channel', provider: 'twilio', has_meta: false },
    ])
    const body = 'أ'.repeat(1601)
    state.draft.name = 'رد الشركة'
    state.draft.keywords = ['حجز']
    state.draft.reply.body = body

    await state.submit()
    expect(save).toHaveBeenCalledWith({
      id: rule?.id, body: expect.objectContaining({ channel_id: null, reply: { body } }),
    })
  })

  it('keeps selected branch channels available and rejects an overlong Twilio reply there', async () => {
    const { state, save } = mountForm({ rule: STORED }, undefined, {}, [
      { id: 5, name: 'Twilio branch channel', provider: 'twilio', has_meta: false },
    ])
    expect(state.channelItems).toContainEqual({ value: '5', label: 'Twilio branch channel' })
    state.draft.channelId = 5
    state.draft.reply.body = 'أ'.repeat(1601)
    await state.submit()
    expect(save).not.toHaveBeenCalled()
    state.draft.reply.body = 'مرحبًا'
    await state.submit()
    expect(save).toHaveBeenCalledWith({
      id: STORED.id, body: expect.objectContaining({ channel_id: 5, reply: { body: 'مرحبًا' } }),
    })
  })

  it('keeps the global draft and shows the reply error returned by the server', async () => {
    const refusal = Object.assign(new Error('Twilio allows up to 1600 characters.'), { field: 'reply' })
    const { state, toast } = mountForm({ rule: STORED }, async () => { throw refusal })
    const body = 'أ'.repeat(1601)
    state.draft.reply.body = body
    await state.submit()
    expect(state.fieldError('reply')).toBe(refusal.message)
    expect(toast).toHaveBeenCalledWith({ title: refusal.message, color: 'error' })
    expect(state.draft.reply.body).toBe(body)
  })

  it('needs an action: a rule with no reply and nothing else to do is not sent', async () => {
    const { state, save } = mountForm()
    state.draft.name = 'x'
    state.draft.keywords = ['x']
    state.draft.replyEnabled = false
    await state.submit()
    expect(save).not.toHaveBeenCalled()
    expect(state.actionError).toBe('inbox.automation.rules.actionRequired')
    state.draft.resolve = true
    await state.submit()
    expect(save).toHaveBeenCalledOnce()
  })

  it('edits a stored rule by id and is clean until something changes', async () => {
    const { state, save } = mountForm({ rule: STORED })
    expect(state.dirty).toBe(false)
    state.draft.matchKind = 'option'
    state.draft.optionId = 'btn_1'
    expect(state.dirty).toBe(true)
    await state.submit()
    expect(save).toHaveBeenCalledWith({ id: 4, body: expect.objectContaining({ match_kind: 'option', option_id: 'btn_1', keywords: [] }) })
    expect(state.dirty).toBe(false)
  })

  it('shows the server\'s message on the field it names', async () => {
    const refusal = Object.assign(new Error('الكلمات مطلوبة'), { field: 'keywords' })
    const { state, toast } = mountForm({ rule: STORED }, async () => { throw refusal })
    state.draft.name = 'اسم جديد'
    await state.submit()
    expect(state.fieldError('keywords')).toBe('الكلمات مطلوبة')
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ color: 'error' }))
  })

  it('needs a channel and a form for a form rule, and sends the form id', async () => {
    const { state, save } = mountForm()
    state.draft.name = 'عند الطلب'
    state.draft.matchKind = 'flow'
    state.draft.resolve = true
    state.draft.replyEnabled = false
    await state.submit()
    expect(save).not.toHaveBeenCalled()
    expect(state.matchError).toBe('inbox.automation.rules.flowNeedsChannel')
    state.draft.channelId = 3
    expect(state.matchError).toBe('inbox.automation.rules.flowRequired')
    state.draft.flowId = 9
    await state.submit()
    expect(save).toHaveBeenCalledWith({ id: undefined, body: expect.objectContaining({ match_kind: 'flow', flow_id: 9, flow_field_key: null, flow_answer_value: null, channel_id: 3, keywords: [], option_id: null }) })
  })

  it('loads form input fields, requires an answer once a field is chosen without firing replyError, and clears condition on flow or channel switch', async () => {
    const { state, save } = mountForm()
    state.draft.name = 'توجيه كشف'
    state.draft.matchKind = 'flow'
    state.draft.channelId = 3
    state.draft.flowId = 9
    state.draft.reply.body = 'مرحبًا بك'

    expect(state.inputFields.map((field: { key: string }) => field.key)).toEqual(['service', 'consent'])
    state.selectFlowField('service')
    expect(state.flowOptionItems).toEqual([{ value: 'o1', label: 'كشف' }, { value: 'o2', label: 'متابعة' }])

    await state.submit()
    expect(save).not.toHaveBeenCalled()
    expect(state.flowAnswerError).toBe('inbox.automation.rules.flowAnswerRequired')
    expect(state.replyError).toBeUndefined()

    state.draft.flowAnswerValue = 'o1'
    await state.submit()
    expect(save).toHaveBeenCalledWith({
      id: undefined,
      body: expect.objectContaining({ match_kind: 'flow', flow_id: 9, flow_field_key: 'service', flow_answer_value: 'o1' }),
    })

    state.draft.flowId = 10
    expect(state.draft.flowFieldKey).toBeNull()
    expect(state.draft.flowAnswerValue).toBe('')

    state.draft.flowFieldKey = 'service'
    state.draft.flowAnswerValue = 'o2'
    state.draft.channelId = 4
    expect(state.draft.flowId).toBeNull()
    expect(state.draft.flowFieldKey).toBeNull()
    expect(state.draft.flowAnswerValue).toBe('')
  })

  it('preserves a saved flow condition before the form finishes loading', () => {
    const saved: InboxRule = {
      ...STORED, match_kind: 'flow', keywords: [], channel: { id: 3, name: 'واتساب' }, flow: { id: 9, name: 'طلب موعد' },
      flow_field_key: 'service', flow_answer_value: 'o1',
    }
    const { state } = mountForm({ rule: saved }, undefined, {})
    expect(state.dirty).toBe(false)
    expect(state.flowFieldItems).toContainEqual({ value: 'service', label: 'service' })
  })

  it('does not offer a form-answer match when forms are unavailable', () => {
    const { state } = mountForm({}, undefined, {}, [], false)
    expect(state.matchItems.map((item: { value: string }) => item.value)).not.toContain('flow')
  })

  it('names the form of a stored form rule and saves it as the server does while the forms feature is unavailable', async () => {
    const rule: InboxRule = { ...STORED, match_kind: 'flow', keywords: [], channel: { id: 3, name: 'واتساب' }, flow: { id: 9, name: 'Form' } }
    const { state, save } = mountForm({ rule }, undefined, {}, [], false)
    expect(state.matchItems.map((item: { value: string }) => item.value)).toContain('flow')
    const markup = await renderTemplate(new URL('../InboxRuleForm.vue', import.meta.url), state, { rule, backTo: '/back' })
    expect(markup).toMatch(/data-testid="inbox-rule-flow-name"[^>]*>Form</)
    expect(markup).not.toContain('InboxFlowPicker')
    state.draft.name = 'اسم جديد'
    await state.submit()
    expect(save).toHaveBeenCalledWith({ id: STORED.id, body: expect.objectContaining({ name: 'اسم جديد', match_kind: 'flow', flow_id: 9 }) })
  })

  describe('stepped mode', () => {
    const stepTag = (markup: string, step: 'when' | 'then' | 'after') =>
      markup.match(new RegExp(`<div[^>]*data-testid="inbox-rule-step-${step}"[^>]*>`))?.[0] ?? ''

    it('shows only the active step block via v-show and renders stepped SharedFormActions', async () => {
      for (const activeStep of ['when', 'then', 'after'] as const) {
        const { state } = mountForm({ activeStep })
        const markup = await renderTemplate(new URL('../InboxRuleForm.vue', import.meta.url), state, { backTo: '/back', activeStep })

        for (const step of ['when', 'then', 'after'] as const) {
          const tag = stepTag(markup, step)
          expect(tag, `${activeStep} -> ${step}`).toContain(`data-testid="inbox-rule-step-${step}"`)
          if (step === activeStep) expect(tag, `${activeStep} -> ${step}`).not.toContain('display:none')
          else expect(tag, `${activeStep} -> ${step}`).toContain('display:none')
        }

        expect(markup).toContain('<SharedFormActions')
        if (activeStep === 'when') {
          expect(markup).toContain('data-testid="inbox-rule-cancel"')
          expect(markup).not.toContain('data-testid="inbox-rule-prev"')
          expect(markup).toContain('data-testid="inbox-rule-next"')
          expect(markup).not.toContain('data-testid="inbox-rule-submit"')
        } else if (activeStep === 'then') {
          expect(markup).toContain('data-testid="inbox-rule-prev"')
          expect(markup).toContain('data-testid="inbox-rule-next"')
          expect(markup).not.toContain('data-testid="inbox-rule-submit"')
        } else {
          expect(markup).toContain('data-testid="inbox-rule-prev"')
          expect(markup).not.toContain('data-testid="inbox-rule-next"')
          expect(markup).toContain('data-testid="inbox-rule-submit"')
        }
      }

      // Full-page mode (no activeStep): all three blocks visible, no stepped navigation buttons.
      const { state } = mountForm({ rule: STORED })
      const fullMarkup = await renderTemplate(new URL('../InboxRuleForm.vue', import.meta.url), state, { rule: STORED, backTo: '/back' })
      for (const step of ['when', 'then', 'after'] as const) {
        expect(stepTag(fullMarkup, step)).not.toContain('display:none')
      }
      expect(fullMarkup).not.toContain('<SharedFormActions')
      expect(fullMarkup).not.toContain('data-testid="inbox-rule-next"')
      expect(fullMarkup).toContain('data-testid="inbox-rule-submit"')
    })

    it('validates the when step without tripping then-step errors prematurely', () => {
      const { state } = mountForm({ activeStep: 'when' })
      expect(state.validateStep('when')).toBe(false)
      expect(state.nameError).toBe('inbox.settings.requiredName')
      expect(state.matchError).toBe('inbox.automation.rules.keywordsRequired')
      expect(state.actionError).toBeUndefined()
      expect(state.replyError).toBeUndefined()

      state.draft.name = 'رد الأسعار'
      expect(state.validateStep('when')).toBe(false)
      expect(state.nameError).toBeUndefined()
      expect(state.matchError).toBe('inbox.automation.rules.keywordsRequired')

      state.draft.keywords = ['سعر']
      expect(state.validateStep('when')).toBe(true)
      expect(state.matchError).toBeUndefined()
    })

    it('validates the then step independently of when-step fields', () => {
      const { state } = mountForm({ activeStep: 'then' })
      // Name and keywords are still empty, yet only then-step rules apply here.
      state.draft.replyEnabled = false
      expect(state.validateStep('then')).toBe(false)
      expect(state.actionError).toBe('inbox.automation.rules.actionRequired')
      expect(state.nameError).toBeUndefined()

      state.draft.replyEnabled = true
      expect(state.validateStep('then')).toBe(false)
      expect(state.actionError).toBeUndefined()
      expect(state.replyError).toBe('inbox.automation.contentRequired')

      state.draft.reply.body = 'أهلًا بك'
      expect(state.validateStep('then')).toBe(true)
      expect(state.replyError).toBeUndefined()
    })

    it('validates all steps on after and emits error-step when an earlier step is invalid', () => {
      const { state, emitted } = mountForm({ activeStep: 'after' })
      expect(state.validateStep('after')).toBe(false)
      expect(emitted).toEqual([['error-step', 'when']])

      state.draft.name = 'رد الأسعار'
      state.draft.keywords = ['سعر']
      state.draft.replyEnabled = false
      expect(state.validateStep('after')).toBe(false)
      expect(emitted).toEqual([['error-step', 'when'], ['error-step', 'then']])

      state.draft.resolve = true
      expect(state.validateStep('after')).toBe(true)
    })

    it('advances via next on enter/submit for steps 1-2 and submits on step 3', async () => {
      const { state, props, save, emitted } = mountForm({ activeStep: 'when' })
      state.draft.name = 'رد الأسعار'
      state.draft.keywords = ['سعر']
      state.draft.reply.body = 'الأسعار في القائمة'

      await state.onFormSubmit()
      expect(save).not.toHaveBeenCalled()
      expect(emitted).toEqual([['next', undefined]])

      props.activeStep = 'then'
      await state.onFormSubmit()
      expect(save).not.toHaveBeenCalled()
      expect(emitted).toEqual([['next', undefined], ['next', undefined]])

      props.activeStep = 'after'
      await state.onFormSubmit()
      expect(save).toHaveBeenCalledOnce()
      expect(emitted).toContainEqual(['saved', expect.objectContaining({ id: 9 })])
    })

    it('emits error-step for mapped server field errors and keeps unmapped errors on after', async () => {
      const whenRefusal = Object.assign(new Error('الكلمات مطلوبة'), { field: 'keywords' })
      const whenCase = mountForm({ activeStep: 'after' }, async () => { throw whenRefusal })
      whenCase.state.draft.name = 'قاعدة'
      whenCase.state.draft.keywords = ['سعر']
      whenCase.state.draft.reply.body = 'مرحبًا'
      await whenCase.state.submit()
      expect(whenCase.emitted).toEqual([['error-step', 'when']])
      expect(whenCase.state.fieldError('keywords')).toBe('الكلمات مطلوبة')

      const thenRefusal = Object.assign(new Error('القسم غير صالح'), { field: 'department_id' })
      const thenCase = mountForm({ activeStep: 'after' }, async () => { throw thenRefusal })
      thenCase.state.draft.name = 'قاعدة'
      thenCase.state.draft.keywords = ['سعر']
      thenCase.state.draft.reply.body = 'مرحبًا'
      await thenCase.state.submit()
      expect(thenCase.emitted).toEqual([['error-step', 'then']])
      expect(thenCase.state.fieldError('department_id')).toBe('القسم غير صالح')

      const genericRefusal = new Error('تعذر الحفظ مؤقتًا')
      const genericCase = mountForm({ activeStep: 'after' }, async () => { throw genericRefusal })
      genericCase.state.draft.name = 'قاعدة'
      genericCase.state.draft.keywords = ['سعر']
      genericCase.state.draft.reply.body = 'مرحبًا'
      await genericCase.state.submit()
      expect(genericCase.emitted).toEqual([])
      expect(genericCase.state.generalServerError).toBe('تعذر الحفظ مؤقتًا')
      // General server alert sits outside the step v-show containers, so it stays visible on every step.
      const genericOnWhen = await renderTemplate(new URL('../InboxRuleForm.vue', import.meta.url), genericCase.state, { backTo: '/back', activeStep: 'when' })
      expect(genericOnWhen).toContain('data-testid="inbox-rule-error"')
      expect(genericOnWhen.indexOf('data-testid="inbox-rule-error"')).toBeLessThan(genericOnWhen.indexOf('data-testid="inbox-rule-step-when"'))
    })

    it('jumps to when and visibly renders inline error when server rejects field "active"', async () => {
      const refusal = Object.assign(new Error('لا يمكن تفعيل القاعدة الآن'), { field: 'active' })
      const { state, emitted } = mountForm({ activeStep: 'after' }, async () => { throw refusal })
      state.draft.name = 'قاعدة'
      state.draft.keywords = ['سعر']
      state.draft.reply.body = 'مرحبًا'
      await state.submit()
      expect(emitted).toEqual([['error-step', 'when']])
      expect(state.fieldError('active')).toBe('لا يمكن تفعيل القاعدة الآن')
      expect(state.generalServerError).toBeUndefined()

      const markup = await renderTemplate(new URL('../InboxRuleForm.vue', import.meta.url), state, { backTo: '/back', activeStep: 'when' })
      expect(stepTag(markup, 'when')).not.toContain('display:none')
      expect(markup).toMatch(/data-testid="inbox-rule-active-error"[^>]*>لا يمكن تفعيل القاعدة الآن</)
    })
  })
})

describe('InboxRuleForm without the team module', () => {
  const routed: InboxRule = { ...STORED, department: { id: 3, name: 'المبيعات' } }
  const submitted = async (props: { rule?: InboxRule }) => {
    const { state, save } = mountForm(props, undefined, {}, [], true, false)
    state.draft.name = 'اسم جديد'
    state.draft.keywords = ['حجز']
    state.draft.replyEnabled = false
    state.draft.resolve = true
    await state.submit()
    return save.mock.calls[0]![0] as { id?: number; body: Record<string, unknown> }
  }

  it('leaves the stored department out of an edit', async () => {
    const { id, body } = await submitted({ rule: routed })
    expect(id).toBe(4)
    expect(body).not.toHaveProperty('department_id')
    expect(body.name).toBe('اسم جديد')
  })

  it('names no department on a new rule, which the server still requires as a field', async () => {
    expect((await submitted({})).body.department_id).toBeNull()
  })
})
