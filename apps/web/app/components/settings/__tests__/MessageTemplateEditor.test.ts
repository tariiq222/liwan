import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  MessageTemplateSchema,
  type MessageTemplate,
  type MessageTemplatePatch,
  type MessageTemplateReset,
  type MessageTemplateTest,
  type MessageTemplateTestResult,
  type MessageTemplateValues,
  type MessageTemplateVariable,
} from '@liwan/contracts'
import { createHostNode, findNode, findNodes, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import {
  computeSmsMetrics,
  findInvalidPlaceholders,
  hasLineBreak,
  messageTemplateErrorKey,
  renderTemplatePreview,
} from '../../../composables/settings/useMessageTemplates'

const filename = resolve(import.meta.dirname, '../MessageTemplateEditor.vue')

const VARIABLES: MessageTemplateVariable[] = [
  { key: 'customer_name', label_ar: 'اسم العميل', label_en: 'Customer name', sample_ar: 'شركة النخيل', sample_en: 'Al-Nakheel Co.' },
  { key: 'invoice_ref', label_ar: 'رقم الفاتورة', label_en: 'Invoice number', sample_ar: 'INV-2026-001', sample_en: 'INV-2026-001' },
  { key: 'amount', label_ar: 'المبلغ', label_en: 'Amount', sample_ar: '1,250 ر.س', sample_en: 'SAR 1,250' },
]

const DEFAULT_VALUES: MessageTemplateValues = {
  subject_ar: 'تذكير سداد {{invoice_ref}}',
  subject_en: 'Payment reminder {{invoice_ref}}',
  body_ar: 'مرحبًا {{customer_name}}،\n\nالفاتورة {{invoice_ref}} مستحقة بمبلغ {{amount}}.',
  body_en: 'Hello {{customer_name}},\n\nInvoice {{invoice_ref}} is due for {{amount}}.',
  sms_ar: 'تذكير: الفاتورة {{invoice_ref}} بمبلغ {{amount}}.',
  sms_en: 'Reminder: invoice {{invoice_ref}} for {{amount}}.',
  whatsapp_template_sid: null,
}

function makeTemplate(
  values: MessageTemplateValues = DEFAULT_VALUES,
  overrides: Partial<Pick<MessageTemplate, 'is_customized' | 'revision' | 'updated_at' | 'channels' | 'auto_channels'>> = {},
): MessageTemplate {
  const preview = {
    subject_ar: renderTemplatePreview(values.subject_ar, VARIABLES, 'ar'),
    subject_en: renderTemplatePreview(values.subject_en, VARIABLES, 'en'),
    body_ar: renderTemplatePreview(values.body_ar, VARIABLES, 'ar'),
    body_en: renderTemplatePreview(values.body_en, VARIABLES, 'en'),
    sms_ar: renderTemplatePreview(values.sms_ar, VARIABLES, 'ar'),
    sms_en: renderTemplatePreview(values.sms_en, VARIABLES, 'en'),
  }
  return MessageTemplateSchema.parse({
    key: 'finance.payment_reminder',
    app: 'finance',
    owner: 'liwan_finance',
    channels: overrides.channels ?? ['email', 'sms'],
    auto_channels: overrides.auto_channels ?? ['email'],
    title_ar: 'تذكير سداد فاتورة',
    title_en: 'Invoice payment reminder',
    description_ar: 'يُرسل للعميل قبل الاستحقاق.',
    description_en: 'Sent to the customer before due date.',
    is_customized: overrides.is_customized ?? false,
    revision: overrides.revision ?? 0,
    updated_at: overrides.updated_at ?? null,
    variables: VARIABLES,
    values,
    defaults: DEFAULT_VALUES,
    preview,
    sms_metrics: {
      ar: computeSmsMetrics(preview.sms_ar),
      en: computeSmsMetrics(preview.sms_en),
    },
  })
}

const formatT = (key: string, params?: Record<string, unknown>) =>
  params && Object.keys(params).length ? `${key}:${JSON.stringify(params)}` : key

const textOf = (node: HostNode | undefined): string => {
  if (!node || node.type === 'comment') return ''
  return (node.text ?? '') + node.children.map(textOf).join('')
}

const byTestId = (root: HostNode, testId: string) => findNode(root, candidate => candidate.props['data-testid'] === testId)

interface MountOptions {
  template?: MessageTemplate
  canEdit?: boolean
  locale?: 'ar' | 'en'
  userEmail?: string
  updateImpl?: (patch: MessageTemplatePatch) => Promise<MessageTemplate>
  resetImpl?: (body: MessageTemplateReset) => Promise<MessageTemplate>
  testImpl?: (body: MessageTemplateTest) => Promise<MessageTemplateTestResult>
  reloadImpl?: () => Promise<MessageTemplate>
}

beforeEach(() => {
  vi.stubGlobal('useI18n', () => ({ t: formatT, locale: Vue.ref('ar') }))
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

async function mountEditor(options: MountOptions = {}) {
  const templateRef = Vue.ref<MessageTemplate>(options.template ?? makeTemplate())
  const localeRef = Vue.ref<'ar' | 'en'>(options.locale ?? 'ar')
  const toastAdd = vi.fn()

  const updateCalls: MessageTemplatePatch[] = []
  const resetCalls: MessageTemplateReset[] = []
  const testCalls: MessageTemplateTest[] = []

  const updateMutate = vi.fn(async (patch: MessageTemplatePatch) => {
    updateCalls.push(patch)
    if (options.updateImpl) return options.updateImpl(patch)
    const nextValues: MessageTemplateValues = {
      ...templateRef.value.values,
      ...(patch.subject_ar !== undefined ? { subject_ar: patch.subject_ar } : {}),
      ...(patch.subject_en !== undefined ? { subject_en: patch.subject_en } : {}),
      ...(patch.body_ar !== undefined ? { body_ar: patch.body_ar } : {}),
      ...(patch.body_en !== undefined ? { body_en: patch.body_en } : {}),
      ...(patch.sms_ar !== undefined ? { sms_ar: patch.sms_ar } : {}),
      ...(patch.sms_en !== undefined ? { sms_en: patch.sms_en } : {}),
    }
    const saved = makeTemplate(nextValues, {
      channels: templateRef.value.channels,
      auto_channels: templateRef.value.auto_channels,
      is_customized: JSON.stringify(nextValues) !== JSON.stringify(DEFAULT_VALUES),
      revision: templateRef.value.revision + 1,
      updated_at: '2026-12-25T12:00:00Z',
    })
    templateRef.value = saved
    return saved
  })

  const resetPending = Vue.ref(false)
  const resetMutate = vi.fn(async (body: MessageTemplateReset) => {
    resetCalls.push(body)
    if (options.resetImpl) return options.resetImpl(body)
    const restored = makeTemplate(DEFAULT_VALUES, {
      channels: templateRef.value.channels,
      auto_channels: templateRef.value.auto_channels,
      is_customized: false,
      revision: 0,
      updated_at: null,
    })
    templateRef.value = restored
    return restored
  })

  const testPending = Vue.ref(false)
  const testMutate = vi.fn(async (body: MessageTemplateTest) => {
    testCalls.push(body)
    if (options.testImpl) return options.testImpl(body)
    if (body.channel === 'email') return { channel: 'email', mail_id: 901, state: 'outgoing' } as const
    return { channel: 'sms', message_id: 902, state: 'queued', segments: 1 } as const
  })

  const reloadTemplate = vi.fn(async () => (options.reloadImpl ? options.reloadImpl() : templateRef.value))

  const Component = loadShared(filename, {
    modules: {
      '@/composables/useApi': { ApiError },
      '@/composables/settings/useSettingsForm': { useSettingsForm },
      '@/composables/settings/useMessageTemplates': {
        computeSmsMetrics,
        findInvalidPlaceholders,
        hasLineBreak,
        messageTemplateErrorKey,
        renderTemplatePreview,
        useUpdateMessageTemplate: () => ({ mutateAsync: updateMutate, isPending: Vue.ref(false) }),
        useResetMessageTemplate: () => ({ mutateAsync: resetMutate, isPending: resetPending }),
        useTestMessageTemplate: () => ({ mutateAsync: testMutate, isPending: testPending }),
      },
    },
    globals: {
      useI18n: () => ({ t: formatT, locale: localeRef }),
      useMe: () => ({
        me: Vue.ref({
          email: options.userEmail ?? 'admin@example.com',
          company: { id: 1, name: 'ليوان' },
        }),
      }),
      useHydrated: () => Vue.ref(true),
      useToast: () => ({ add: toastAdd }),
    },
  })

  const stubs: Record<string, Vue.Component> = {
    ...DEFAULT_STUBS,
    SharedSettingsCard: Vue.defineComponent({
      inheritAttrs: false,
      props: ['id', 'title', 'description', 'canEdit', 'dirty', 'saving', 'reloading', 'conflict', 'message', 'reloadFailed', 'onSave', 'onRevert', 'onReload'],
      setup(props, { attrs, slots }) {
        return () => Vue.h(
          'section',
          {
            ...attrs,
            dirty: props.dirty,
            conflict: props.conflict,
            message: props.message,
            canEdit: props.canEdit,
            onSave: () => props.onSave?.(),
            onRevert: () => props.onRevert?.(),
            onReload: () => props.onReload?.(),
          },
          [slots.actions?.(), slots.default?.()],
        )
      },
    }),
    SharedRecordSection: Vue.defineComponent({
      inheritAttrs: false,
      props: ['id', 'variant', 'title', 'description'],
      setup(props, { attrs, slots }) {
        return () => Vue.h('section', { ...attrs, id: props.id }, slots.default?.())
      },
    }),
    SharedStatusBadge: Vue.defineComponent({
      inheritAttrs: false,
      props: ['tone', 'label'],
      setup(props, { attrs }) {
        return () => Vue.h('span', { ...attrs, 'data-tone': props.tone }, props.label)
      },
    }),
    SharedSubCard: Vue.defineComponent({
      inheritAttrs: false,
      props: ['tone', 'selected', 'as'],
      setup(props, { attrs, slots }) {
        return () => Vue.h(props.as ?? 'div', { ...attrs, 'data-slot': 'sub-card', 'data-tone': props.tone ?? 'default' }, slots.default?.())
      },
    }),
    SharedSegmentedControl: Vue.defineComponent({
      inheritAttrs: false,
      props: ['modelValue', 'items', 'label', 'disabled', 'size'],
      emits: ['update:modelValue'],
      setup(props, { attrs, emit }) {
        return () => Vue.h(
          'div',
          { ...attrs, role: 'group', 'aria-label': props.label, 'data-slot': 'segmented-control' },
          ((props.items as Array<{ value: string; label: string; testId?: string; disabled?: boolean }>) ?? []).map(item =>
            Vue.h('button', {
              type: 'button',
              disabled: Boolean(props.disabled || item.disabled),
              'aria-pressed': item.value === props.modelValue,
              'data-value': item.value,
              'data-testid': item.testId,
              onClick: () => {
                if (!props.disabled && !item.disabled) emit('update:modelValue', item.value)
              },
            }, item.label),
          ),
        )
      },
    }),
    SharedInlineConfirm: Vue.defineComponent({
      inheritAttrs: false,
      props: ['title', 'description', 'confirmLabel', 'cancelLabel', 'pending', 'disabled', 'color'],
      emits: ['confirm', 'cancel'],
      setup(props, { attrs, emit }) {
        return () => Vue.h(
          'div',
          { ...attrs, role: 'alert', 'data-testid': 'inline-confirm', 'data-color': props.color },
          [
            Vue.h('p', props.title),
            props.description ? Vue.h('p', props.description) : null,
            Vue.h('button', {
              type: 'button',
              disabled: Boolean(props.pending),
              'data-testid': 'inline-confirm-cancel',
              onClick: () => {
                if (!props.pending) emit('cancel')
              },
            }, props.cancelLabel ?? 'app.cancel'),
            Vue.h('button', {
              type: 'button',
              disabled: Boolean(props.disabled),
              'data-testid': 'inline-confirm-action',
              onClick: () => {
                if (!props.disabled) emit('confirm')
              },
            }, props.confirmLabel),
          ],
        )
      },
    }),
    UFormField: Vue.defineComponent({
      inheritAttrs: false,
      props: ['name', 'label', 'error'],
      setup(props, { attrs, slots }) {
        return () => Vue.h('div', { ...attrs, 'data-field': props.name, 'data-error': props.error ?? '' }, slots.default?.())
      },
    }),
    UInput: Vue.defineComponent({
      inheritAttrs: false,
      props: ['modelValue', 'disabled'],
      emits: ['update:modelValue', 'focus'],
      setup(props, { attrs, emit }) {
        return () => Vue.h('input', {
          ...attrs,
          value: props.modelValue,
          disabled: props.disabled,
          'onUpdate:modelValue': (val: string) => emit('update:modelValue', val),
          onFocus: () => emit('focus'),
        })
      },
    }),
    UTextarea: Vue.defineComponent({
      inheritAttrs: false,
      props: ['modelValue', 'disabled'],
      emits: ['update:modelValue', 'focus'],
      setup(props, { attrs, emit }) {
        return () => Vue.h('textarea', {
          ...attrs,
          value: props.modelValue,
          disabled: props.disabled,
          'onUpdate:modelValue': (val: string) => emit('update:modelValue', val),
          onFocus: () => emit('focus'),
        })
      },
    }),
    UButton: Vue.defineComponent({
      inheritAttrs: false,
      props: ['label', 'disabled', 'loading'],
      emits: ['click'],
      setup(props, { attrs, slots, emit }) {
        return () => Vue.h(
          'button',
          {
            ...attrs,
            disabled: props.disabled,
            onClick: () => {
              if (!props.disabled) emit('click')
            },
          },
          [props.label ?? null, slots.default?.()],
        )
      },
    }),
    UBadge: Vue.defineComponent({
      inheritAttrs: false,
      props: ['label', 'color'],
      setup(props, { attrs }) {
        return () => Vue.h('span', { ...attrs, 'data-badge-color': props.color }, props.label)
      },
    }),
    UAlert: Vue.defineComponent({
      inheritAttrs: false,
      props: ['title', 'description', 'color', 'role'],
      setup(props, { attrs, slots }) {
        return () => Vue.h(
          'div',
          { ...attrs, role: props.role, 'data-alert-color': props.color },
          [props.title ? Vue.h('p', props.title) : null, props.description ? Vue.h('p', props.description) : null, slots.actions?.()],
        )
      },
    }),
  }

  const Host = Vue.defineComponent({
    setup() {
      return () => Vue.h(Component, {
        template: templateRef.value,
        canEdit: options.canEdit ?? true,
        reloadTemplate,
      })
    },
  })

  const app = hostRenderer.createApp(Host)
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const root = createHostNode()
  app.mount(root)
  await Vue.nextTick()

  return {
    root,
    templateRef,
    toastAdd,
    updateCalls,
    resetCalls,
    testCalls,
    reloadTemplate,
    card: () => byTestId(root, 'message-template-editor')!,
    has: (testId: string) => byTestId(root, testId) !== undefined,
    text: (testId: string) => textOf(byTestId(root, testId)).trim(),
    valueOf: (testId: string) => String(byTestId(root, testId)?.props.value ?? ''),
    fieldError: (name: string) => String(findNode(root, candidate => candidate.props['data-field'] === name)?.props['data-error'] ?? ''),
    async setInput(testId: string, value: string) {
      const node = byTestId(root, testId)!
      const handler = node.props['onUpdate:modelValue'] as (next: string) => void
      handler(value)
      await Vue.nextTick()
    },
    async focus(testId: string) {
      const node = byTestId(root, testId)!
      const handler = node.props.onFocus as () => void
      handler()
      await Vue.nextTick()
    },
    async click(testId: string) {
      const node = byTestId(root, testId)!
      const handler = node.props.onClick as () => void | Promise<void>
      await handler()
      await Vue.nextTick()
      await Promise.resolve()
      await Vue.nextTick()
    },
    async save() {
      const handler = byTestId(root, 'message-template-editor')!.props.onSave as () => Promise<void> | void
      await handler()
      await Promise.resolve()
      await Vue.nextTick()
    },
    async reload() {
      const handler = byTestId(root, 'message-template-editor')!.props.onReload as () => Promise<void> | void
      await handler()
      await Promise.resolve()
      await Vue.nextTick()
    },
  }
}

describe('MessageTemplateEditor', () => {
  it('renders live Email and SMS previews with sample values for both Arabic and English', async () => {
    const editor = await mountEditor()

    // Initial state: Arabic Email preview with substituted sample values.
    expect(editor.text('template-preview-subject')).toBe('تذكير سداد INV-2026-001')
    expect(editor.text('template-preview-body')).toContain('مرحبًا شركة النخيل،')
    expect(editor.text('template-preview-body')).toContain('الفاتورة INV-2026-001 مستحقة بمبلغ 1,250 ر.س.')

    // Switch language to English -> English sample values appear.
    await editor.click('template-lang-en')
    expect(editor.text('template-preview-subject')).toBe('Payment reminder INV-2026-001')
    expect(editor.text('template-preview-body')).toContain('Hello Al-Nakheel Co.,')
    expect(editor.text('template-preview-body')).toContain('Invoice INV-2026-001 is due for SAR 1,250.')

    // Switch channel to SMS -> manual SMS hint shows (auto_channels = ['email']) and SMS preview renders.
    await editor.click('template-channel-sms')
    expect(editor.has('template-manual-sms-hint')).toBe(true)
    expect(editor.text('template-preview-sms')).toBe('Reminder: invoice INV-2026-001 for SAR 1,250.')

    // Switch back to Arabic on SMS -> Arabic SMS preview renders.
    await editor.click('template-lang-ar')
    expect(editor.text('template-preview-sms')).toBe('تذكير: الفاتورة INV-2026-001 بمبلغ 1,250 ر.س.')
  })

  it('inserts {{var}} into the active field when clicking a variable chip and updates live preview immediately', async () => {
    const editor = await mountEditor()

    // Default active field on Email is body: clicking amount inserts {{amount}} into body_ar.
    await editor.click('template-var-amount')
    expect(editor.valueOf('template-body-input')).toContain('{{amount}}')
    expect(editor.valueOf('template-body-input').endsWith('{{amount}}')).toBe(true)
    expect(editor.text('template-preview-body').endsWith('1,250 ر.س')).toBe(true)
    expect(editor.card().props.dirty).toBe(true)

    // Focusing subject switches insertion target to subject_ar.
    await editor.focus('template-subject-input')
    await editor.click('template-var-customer_name')
    expect(editor.valueOf('template-subject-input')).toBe('تذكير سداد {{invoice_ref}}{{customer_name}}')
    expect(editor.text('template-preview-subject')).toBe('تذكير سداد INV-2026-001شركة النخيل')

    // Switching to SMS targets sms_ar.
    await editor.click('template-channel-sms')
    await editor.click('template-var-customer_name')
    expect(editor.valueOf('template-sms-input').endsWith('{{customer_name}}')).toBe(true)
    expect(editor.text('template-preview-sms')).toContain('شركة النخيل')
  })

  it('validates unknown placeholders and blocks PATCH with a field warning', async () => {
    const editor = await mountEditor()

    await editor.setInput('template-body-input', 'مرحبًا {{customer_name}}، الرمز {{bogus_var}}')
    await editor.save()

    expect(editor.updateCalls).toEqual([])
    expect(editor.fieldError('body_ar')).toContain('settings.messageTemplates.validation.unknownPlaceholder')
    expect(editor.fieldError('body_ar')).toContain('{{bogus_var}}')
    expect(editor.card().props.message).toBeTruthy()

    // Editing the body clears the field error.
    await editor.setInput('template-body-input', 'مرحبًا {{customer_name}}')
    expect(editor.fieldError('body_ar')).toBe('')
  })

  it('validates subject line breaks and blocks PATCH with a field warning', async () => {
    const editor = await mountEditor()

    await editor.setInput('template-subject-input', 'السطر الأول\nالسطر الثاني')
    await editor.save()

    expect(editor.updateCalls).toEqual([])
    expect(editor.fieldError('subject_ar')).toBe('settings.messageTemplates.validation.subjectLineBreak')
    expect(editor.card().props.message).toBeTruthy()
  })

  it('displays live UCS-2 vs GSM-7 SMS metrics badge and multi-segment warning as SMS copy changes', async () => {
    const editor = await mountEditor()
    await editor.click('template-channel-sms')

    // Arabic SMS uses UCS-2 (1 segment, 70 per segment).
    expect(editor.text('template-sms-metrics')).toContain('settings.messageTemplates.sms.encodingUcs2')
    expect(editor.text('template-sms-metrics')).toContain('"segments":1')
    expect(editor.text('template-sms-metrics')).toContain('"perSegment":70')
    expect(editor.text('template-sms-metrics')).not.toContain('multiSegmentWarning')

    // Extending Arabic SMS past 70 chars triggers 2-segment UCS-2 warning (67 per segment).
    await editor.setInput('template-sms-input', 'أ'.repeat(75))
    expect(editor.text('template-sms-metrics')).toContain('settings.messageTemplates.sms.encodingUcs2')
    expect(editor.text('template-sms-metrics')).toContain('"chars":75')
    expect(editor.text('template-sms-metrics')).toContain('"segments":2')
    expect(editor.text('template-sms-metrics')).toContain('"perSegment":67')
    expect(editor.text('template-sms-metrics')).toContain('settings.messageTemplates.sms.multiSegmentWarning')

    // Switching to English ASCII SMS uses GSM-7 (1 segment, 160 per segment).
    await editor.click('template-lang-en')
    expect(editor.text('template-sms-metrics')).toContain('settings.messageTemplates.sms.encodingGsm7')
    expect(editor.text('template-sms-metrics')).toContain('"segments":1')
    expect(editor.text('template-sms-metrics')).toContain('"perSegment":160')
    expect(editor.text('template-sms-metrics')).not.toContain('multiSegmentWarning')

    // Extending English ASCII SMS past 160 chars triggers 2-segment GSM-7 warning (153 per segment).
    await editor.setInput('template-sms-input', 'a'.repeat(165))
    expect(editor.text('template-sms-metrics')).toContain('settings.messageTemplates.sms.encodingGsm7')
    expect(editor.text('template-sms-metrics')).toContain('"chars":165')
    expect(editor.text('template-sms-metrics')).toContain('"segments":2')
    expect(editor.text('template-sms-metrics')).toContain('"perSegment":153')
    expect(editor.text('template-sms-metrics')).toContain('settings.messageTemplates.sms.multiSegmentWarning')
  })

  it('uses SharedInlineConfirm without a modal and restores default values on confirm', async () => {
    const customized = makeTemplate(
      { ...DEFAULT_VALUES, subject_ar: 'عنوان مخصّص {{invoice_ref}}' },
      { is_customized: true, revision: 2, updated_at: '2026-12-25T09:00:00Z' },
    )
    const editor = await mountEditor({ template: customized })

    expect(editor.has('template-reset-section')).toBe(true)
    expect(editor.has('template-reset-trigger')).toBe(true)
    expect(editor.has('inline-confirm')).toBe(false)

    // Opening confirmation renders SharedInlineConfirm (never a modal dialog) and disables the trigger.
    await editor.click('template-reset-trigger')
    expect(editor.has('inline-confirm')).toBe(true)
    expect(editor.has('inline-confirm-action')).toBe(true)
    expect(editor.has('inline-confirm-cancel')).toBe(true)
    expect(byTestId(editor.root, 'template-reset-trigger')?.props.disabled).toBe(true)
    expect(findNodes(editor.root, node => node.props.role === 'dialog')).toEqual([])

    // Cancel closes the inline confirmation without calling reset and re-enables the trigger.
    await editor.click('inline-confirm-cancel')
    expect(editor.has('inline-confirm')).toBe(false)
    expect(byTestId(editor.root, 'template-reset-trigger')?.props.disabled).toBe(false)
    expect(editor.resetCalls).toEqual([])

    // Confirm calls POST /reset with the current revision, adopts defaults, hides reset section, and toasts.
    await editor.click('template-reset-trigger')
    await editor.click('inline-confirm-action')
    expect(editor.resetCalls).toEqual([{ revision: 2 }])
    expect(editor.valueOf('template-subject-input')).toBe(DEFAULT_VALUES.subject_ar)
    expect(editor.has('template-reset-section')).toBe(false)
    expect(editor.toastAdd).toHaveBeenCalledWith({
      title: 'settings.messageTemplates.reset.doneToast',
      color: 'success',
    })
  })

  it('resets while dirty without flashing a 409 conflict and disables reset while saving', async () => {
    const customized = makeTemplate(
      { ...DEFAULT_VALUES, subject_ar: 'عنوان مخصّص {{invoice_ref}}' },
      { is_customized: true, revision: 2, updated_at: '2026-12-25T09:00:00Z' },
    )
    const conflictsSeen: boolean[] = []
    let releaseSave!: (saved: MessageTemplate) => void
    const editor = await mountEditor({
      template: customized,
      updateImpl: () => new Promise<MessageTemplate>((resolvePromise) => {
        releaseSave = resolvePromise
      }),
    })

    // Dirty the draft, open inline confirm, and track any transient conflict flag during reset.
    await editor.setInput('template-subject-input', 'مسودة غير محفوظة {{invoice_ref}}')
    expect(editor.card().props.dirty).toBe(true)

    const stopWatch = Vue.watch(() => editor.card().props.conflict, (value) => {
      conflictsSeen.push(Boolean(value))
    }, { flush: 'sync' })

    await editor.click('template-reset-trigger')
    await editor.click('inline-confirm-action')
    stopWatch()

    expect(conflictsSeen).not.toContain(true)
    expect(editor.card().props.conflict).toBe(false)
    expect(editor.card().props.message).toBe('')
    expect(editor.valueOf('template-subject-input')).toBe(DEFAULT_VALUES.subject_ar)
    expect(editor.has('template-reset-section')).toBe(false)

    // While a save is in flight, reset trigger and inline confirm action stay disabled.
    const savingEditor = await mountEditor({
      template: customized,
      updateImpl: () => new Promise<MessageTemplate>((resolvePromise) => {
        releaseSave = resolvePromise
      }),
    })
    await savingEditor.setInput('template-subject-input', 'تعديل قيد الحفظ {{invoice_ref}}')
    await savingEditor.click('template-reset-trigger')
    const savePromise = savingEditor.save()
    await Vue.nextTick()

    expect(byTestId(savingEditor.root, 'template-reset-trigger')?.props.disabled).toBe(true)
    expect(byTestId(savingEditor.root, 'inline-confirm-action')?.props.disabled).toBe(true)
    await savingEditor.click('inline-confirm-action')
    expect(savingEditor.resetCalls).toEqual([])

    const nextSaved = makeTemplate(
      { ...DEFAULT_VALUES, subject_ar: 'تعديل قيد الحفظ {{invoice_ref}}' },
      { is_customized: true, revision: 3, updated_at: '2026-12-25T12:15:00Z' },
    )
    savingEditor.templateRef.value = nextSaved
    releaseSave(nextSaved)
    await savePromise
    await Vue.nextTick()
    expect(byTestId(savingEditor.root, 'inline-confirm-action')?.props.disabled).toBe(false)
  })

  it('hides the reset section when the template is default or read-only', async () => {
    const defaultEditor = await mountEditor({ template: makeTemplate() })
    expect(defaultEditor.has('template-reset-section')).toBe(false)

    const readOnlyEditor = await mountEditor({
      template: makeTemplate(DEFAULT_VALUES, { is_customized: true, revision: 1, updated_at: '2026-12-25T09:00:00Z' }),
      canEdit: false,
    })
    expect(readOnlyEditor.has('template-reset-section')).toBe(false)
  })

  it('sends test email and test SMS using the unsaved draft and renders inline success and error feedback', async () => {
    const editor = await mountEditor()

    // Edit subject without saving, then send test email -> unsaved draft is sent.
    await editor.setInput('template-subject-input', 'مسودة اختبار {{invoice_ref}}')
    await editor.click('template-test-send-email')

    expect(editor.testCalls).toHaveLength(1)
    expect(editor.testCalls[0]).toMatchObject({
      channel: 'email',
      lang: 'ar',
      draft: { subject_ar: 'مسودة اختبار {{invoice_ref}}' },
    })
    expect(editor.text('template-test-feedback')).toContain('settings.messageTemplates.test.emailSent')
    expect(byTestId(editor.root, 'template-test-feedback')?.props['data-alert-color']).toBe('success')

    // Test SMS requires a phone number first.
    await editor.click('template-test-send-sms')
    expect(editor.fieldError('test-sms-phone')).toBe('settings.messageTemplates.validation.phoneRequired')
    expect(editor.testCalls).toHaveLength(1)

    // Providing a phone sends test SMS and displays inline confirmation.
    await editor.setInput('template-test-phone', '+966500000001')
    expect(editor.fieldError('test-sms-phone')).toBe('')
    await editor.click('template-test-send-sms')

    expect(editor.testCalls).toHaveLength(2)
    expect(editor.testCalls[1]).toMatchObject({
      channel: 'sms',
      lang: 'ar',
      to: '+966500000001',
    })
    expect(editor.text('template-test-feedback')).toContain('settings.messageTemplates.test.smsSent')
    expect(byTestId(editor.root, 'template-test-feedback')?.props['data-alert-color']).toBe('success')

    // Backend refusal shows localized inline error alert.
    const failingEditor = await mountEditor({
      testImpl: async () => {
        throw new ApiError(422, 'mail_domain_unverified', 'verify domain')
      },
    })
    await failingEditor.click('template-test-send-email')
    expect(failingEditor.text('template-test-feedback')).toContain('settings.messageTemplates.errors.unverifiedDomain')
    expect(byTestId(failingEditor.root, 'template-test-feedback')?.props['data-alert-color']).toBe('error')
  })

  it('scopes test-send draft payloads per channel and reveals the invalid field on validation failure', async () => {
    const editor = await mountEditor()

    // Poison body_ar with an invalid placeholder: test SMS still succeeds and sends ONLY sms_ar/sms_en.
    await editor.setInput('template-body-input', 'مرحبًا {{bad}}')
    await editor.setInput('template-test-phone', '+966500000001')
    await editor.click('template-test-send-sms')

    expect(editor.testCalls).toHaveLength(1)
    expect(editor.testCalls[0]).toEqual({
      channel: 'sms',
      lang: 'ar',
      to: '+966500000001',
      draft: {
        sms_ar: DEFAULT_VALUES.sms_ar,
        sms_en: DEFAULT_VALUES.sms_en,
      },
    })
    expect(editor.text('template-test-feedback')).toContain('settings.messageTemplates.test.smsSent')

    // Fix body_ar and poison sms_ar with a stray '{{': test email succeeds and sends ONLY email fields.
    await editor.setInput('template-body-input', DEFAULT_VALUES.body_ar)
    await editor.click('template-channel-sms')
    await editor.setInput('template-sms-input', 'رسالة {{ غير مكتملة')
    await editor.click('template-test-send-email')

    expect(editor.testCalls).toHaveLength(2)
    expect(editor.testCalls[1]).toEqual({
      channel: 'email',
      lang: 'ar',
      draft: {
        subject_ar: DEFAULT_VALUES.subject_ar,
        subject_en: DEFAULT_VALUES.subject_en,
        body_ar: DEFAULT_VALUES.body_ar,
        body_en: DEFAULT_VALUES.body_en,
      },
    })
    expect(editor.text('template-test-feedback')).toContain('settings.messageTemplates.test.emailSent')

    // When test email fails validation in the inactive language tab (body_en while viewing ar), revealField surfaces it.
    await editor.click('template-channel-email')
    await editor.click('template-lang-en')
    await editor.setInput('template-body-input', 'Hello {{unknown_en}}')
    await editor.click('template-lang-ar')
    await editor.click('template-test-send-email')

    expect(editor.testCalls).toHaveLength(2)
    expect(editor.fieldError('body_en')).toContain('{{unknown_en}}')
    expect(byTestId(editor.root, 'template-lang-en')?.props['aria-pressed']).toBe(true)
    expect(byTestId(editor.root, 'template-test-feedback')?.props['data-alert-color']).toBe('error')
  })

  it('handles 409 conflict by locking the card until reloaded with current server values', async () => {
    const serverLatest = makeTemplate(
      { ...DEFAULT_VALUES, subject_ar: 'عنوان محدث من الخادم {{invoice_ref}}' },
      { is_customized: true, revision: 3, updated_at: '2026-12-25T11:30:00Z' },
    )
    const editor = await mountEditor({
      updateImpl: async () => {
        throw new ApiError(409, 'conflict', 'stale revision')
      },
      reloadImpl: async () => serverLatest,
    })

    await editor.setInput('template-subject-input', 'محاولة قديمة {{invoice_ref}}')
    await editor.save()

    expect(editor.card().props.conflict).toBe(true)
    expect(byTestId(editor.root, 'template-subject-input')?.props.disabled).toBe(true)

    await editor.reload()
    expect(editor.card().props.conflict).toBe(false)
    expect(editor.valueOf('template-subject-input')).toBe('عنوان محدث من الخادم {{invoice_ref}}')
    expect(byTestId(editor.root, 'template-subject-input')?.props.disabled).toBe(false)
  })
})
