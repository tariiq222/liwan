import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

// A thread holds one `action` block: the newest pending card. An older pending card is tinted, a resolved one is a quiet line.
const stubs = {
  ...DEFAULT_STUBS,
  SharedRecordSection: Vue.defineComponent({
    inheritAttrs: false,
    props: { variant: String },
    setup(props, { attrs, slots }) { return () => Vue.h('section', { ...attrs, 'data-variant': props.variant }, slots.default?.()) },
  }),
  AiResolvedLine: Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs }) { return () => Vue.h('p', { ...attrs, 'data-resolved': '' }) } }),
}
const messages = {
  'ai.confirm.read': 'أريد تشغيل هذه القراءة: {summary}',
  'ai.confirm.unavailable': 'تعذّر عرض تفاصيل هذا الإجراء. حدّث الصفحة قبل الموافقة.',
  'ai.confirm.approved': 'نُفّذ بعد تأكيدك', 'ai.confirm.rejected': 'أُلغي',
}
const card = (name: 'AiConfirmCard' | 'AiDraftCard', props: Record<string, unknown>) =>
  renderShared(resolve(import.meta.dirname, `../${name}.vue`), { summary: 's', ...props }, {}, { stubs, messages })
// The HTML of one button of a rendered card, by its test id.
const button = (html: string, testId: string) => html.match(new RegExp(`<button[^>]*data-testid="${testId}"[^>]*>`))![0]

describe.each(['AiConfirmCard', 'AiDraftCard'] as const)('%s', (name) => {
  it('is the action block when it is the latest pending card (the default)', async () => {
    expect(await card(name, { state: 'pending' })).toContain('data-variant="action"')
    expect(await card(name, { state: 'pending', latest: true })).toContain('data-variant="action"')
  })

  it('is tinted when an older pending card', async () => {
    const html = await card(name, { state: 'pending', latest: false })
    expect(html).toContain('data-variant="tinted"')
    expect(html).not.toContain('data-variant="action"')
  })

  it('is a quiet resolved line once decided, whatever latest says', async () => {
    const html = await card(name, { state: 'approved', latest: true })
    expect(html).toContain('data-resolved')
    expect(html).not.toContain('data-variant')
  })
})

describe('AiDraftCard busy and disabled state', () => {
  it('disables draft actions and marks discard as loading when busy', async () => {
    const html = await card('AiDraftCard', { state: 'pending', disabled: true, busy: true })
    expect(html).toMatch(/disabled[^>]*loading="true"[^>]*data-testid="ai-draft-discard"/)
    expect(html).toMatch(/disabled[^>]*data-testid="ai-draft-open"/)
  })
})

describe('AiConfirmCard sentence', () => {
  it('says what a change will do, as Odoo wrote it', async () => {
    const html = await card('AiConfirmCard', { state: 'pending', summary: 'سأغيّر حالة المهمة «تقرير» (رقم 7، مشروع «بوابة») إلى «منجز»' })
    expect(html).toContain('سأغيّر حالة المهمة «تقرير» (رقم 7، مشروع «بوابة») إلى «منجز»')
    expect(html).not.toContain('أريد تشغيل هذه القراءة')
  })

  it('puts the approval of a read as the assistant asking to run it', async () => {
    const html = await card('AiConfirmCard', { state: 'pending', read: true, summary: 'يعرض مهام المستخدم' })
    expect(html).toContain('أريد تشغيل هذه القراءة: يعرض مهام المستخدم')
    expect(await card('AiConfirmCard', { state: 'approved', read: true, summary: 'يعرض مهام المستخدم' })).toContain('data-resolved')
  })
})

describe.each([
  ['AiConfirmCard', 'inline-confirm-action', 'inline-confirm-cancel'],
  ['AiDraftCard', 'ai-draft-open', 'ai-draft-discard'],
] as const)('%s without details', (name, approve, reject) => {
  it('says the details are unavailable, disables approving and keeps rejecting possible', async () => {
    const html = await card(name, { state: 'pending', summary: null })
    expect(html).toContain('تعذّر عرض تفاصيل هذا الإجراء. حدّث الصفحة قبل الموافقة.')
    expect(button(html, approve)).toContain('disabled')
    expect(button(html, reject)).not.toContain('disabled')
  })

  it('enables approving once the call is described', async () => {
    const html = await card(name, { state: 'pending', summary: 'وصف' })
    expect(button(html, approve)).not.toContain('disabled')
    expect(button(html, reject)).not.toContain('disabled')
  })

  it('still lets a streaming or busy card block both buttons', async () => {
    const html = await card(name, { state: 'pending', summary: null, disabled: true })
    expect(button(html, reject)).toContain('disabled')
  })
})

describe('AiToolTrace of a read that left the catalog', () => {
  it('says so in its own words and still lets a stalled read be retried', async () => {
    const messages = { 'ai.tool.unavailable': 'قراءة لم تعد متاحة لك', 'ai.tool.retry': 'أعد المحاولة', 'ai.confirm.unavailable': 'تعذّر عرض تفاصيل هذا الإجراء. حدّث الصفحة قبل الموافقة.' }
    const html = await renderShared(resolve(import.meta.dirname, '../AiToolTrace.vue'), { summary: null, state: 'stalled' }, {}, { stubs, messages })
    expect(html).toContain('قراءة لم تعد متاحة لك')
    expect(html).not.toContain('قبل الموافقة')
    expect(button(html, 'ai-tool-retry')).not.toContain('disabled')
  })

  it('emits the retry when the button is pressed', async () => {
    const emitted: string[] = []
    let press: (() => void) | undefined
    // The button stub hands its click handler to the test, as a user's press would call it.
    const UButton = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => { press = attrs.onClick as () => void; return Vue.h('button', { 'data-testid': attrs['data-testid'], disabled: attrs.disabled }) } })
    await renderShared(resolve(import.meta.dirname, '../AiToolTrace.vue'), { summary: null, state: 'stalled', onRetry: () => emitted.push('retry') }, {}, { stubs: { ...stubs, UButton } })
    press?.()
    expect(emitted).toEqual(['retry'])
  })
})
