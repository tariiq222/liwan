import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import { renderToString } from 'vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'
import ar from '../../../../i18n/locales/ar/subscriptions.json'
import en from '../../../../i18n/locales/en/subscriptions.json'
import { formatDate, formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { vueBindings } from '../../../../tests/vueBindings'
import { activeSubscription, endedSubscription, foundingSubscription, overdueSubscription, subscriptionRows, suspendedSubscription } from '../../../../stories/subscriptions/subscriptionsFixtures'
import { newSubscriptionLine, subscriptionLinesBody, subscriptionLinesDraft } from '../../../composables/subscriptions/subscriptionsDraft'
import * as status from '../../../composables/subscriptions/subscriptionsStatus'

// The compiled component with its script's imports supplied by name, so it runs without Nuxt's auto-imports.
function compile(file: string) {
  const filename = resolve(import.meta.dirname, `../${file}`)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = compileScript(descriptor, { id: file, inlineTemplate: true }).content
    .replace(/^import\s*\{([^}]*)\}\s*from\s*['"]vue['"];?\s*$/gm, (_, names: string) => `const {${names.replace(/ as /g, ': ')}} = Vue`)
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  return ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
}

const globals = {
  Vue, ...vueBindings, ...status, formatDate, formatDateTime,
  useI18n: () => ({ locale: Vue.ref('en'), t: (key: string, params?: Record<string, string | number>) => params ? `${key} ${Object.values(params).join(' ')}` : key }),
  formatCurrency: (amount: number, currency: string) => `${amount.toFixed(2)} ${currency}`,
}

function stubs(app: Vue.App) {
  const section = (name: string) => Vue.defineComponent({ name, props: ['title', 'variant', 'tone', 'label', 'value'], setup: (props, { slots, attrs }) => () => Vue.h('section', { 'data-testid': attrs['data-testid'], 'data-tone': props.tone }, [props.title, props.label, props.value, slots.default?.()]) })
  for (const name of ['SharedRecordSection', 'SharedPropertiesPanel']) app.component(name, section(name))
  app.component('UAlert', Vue.defineComponent({ props: ['title'], setup: (props, { attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'] }, props.title) }))
  app.component('SharedStatusBadge', Vue.defineComponent({ props: ['label', 'tone'], setup: (props, { attrs }) => () => Vue.h('span', { 'data-testid': attrs['data-testid'], 'data-tone': props.tone }, props.label) }))
  app.component('SharedPropertyRow', Vue.defineComponent({ props: ['label', 'value'], setup: (props, { slots, attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'] }, [props.label, ' ', props.value, slots.default?.()]) }))
  return app
}

async function render(file: string, props: Record<string, unknown>, locale?: 'ar' | 'en') {
  const bindings = locale ? { ...globals, useI18n: () => createI18n({ legacy: false, locale, messages: { ar, en } }).global } : globals
  const component = new Function(...Object.keys(bindings), compile(file))(...Object.values(bindings))
  // The date helpers wrap each date in a left-to-right isolate; the text is read without it.
  return (await renderToString(stubs(Vue.createSSRApp(component, props)))).replace(/[\u2066\u2069]/g, '')
}

describe('SubscriptionsStatusTags', () => {
  it('shows the status, and the overdue and stopped-renewal facts only when they hold', async () => {
    const plain = await render('SubscriptionsStatusTags.vue', { subscription: { status: 'active', overdue: false, renewal_stopped: false } })
    expect(plain).toContain('subscriptions.status.active')
    expect(plain).toContain('data-tone="success"')
    expect(plain).not.toContain('subscriptions.overdue')
    expect(plain).not.toContain('subscriptions.renewalStopped')
    const both = await render('SubscriptionsStatusTags.vue', { subscription: { status: 'suspended', overdue: true, renewal_stopped: true } })
    expect(both).toContain('data-tone="warning"')
    expect(both).toContain('subscriptions.overdue')
    expect(both).toContain('subscriptions.renewalStopped')
  })

  it('reads every status of the list rows', async () => {
    for (const row of subscriptionRows) expect(await render('SubscriptionsStatusTags.vue', { subscription: row })).toContain(`subscriptions.status.${row.status}`)
  })
})

describe('SubscriptionsCharges', () => {
  it('says there is no charge yet before an invoice is reported', async () => {
    const html = await render('SubscriptionsCharges.vue', { subscription: foundingSubscription })
    expect(html).toContain('subscriptions.charges.empty')
    expect(html).not.toContain('subscriptions-charge-')
  })

  it('lists a charge with its period, its total, its invoice and how it was settled', async () => {
    const html = await render('SubscriptionsCharges.vue', { subscription: activeSubscription })
    expect(html).toContain('data-testid="subscriptions-charge-31"')
    expect(html).toContain('01/11/2026 - 30/11/2026')
    expect(html).toContain('1300.00 SAR')
    expect(html).toContain('#9001')
    expect(html).toContain('subscriptions.charges.standing.paid')
  })

  it('shows an invoiced charge not settled yet as invoiced', async () => {
    const html = await render('SubscriptionsCharges.vue', { subscription: overdueSubscription })
    expect(html).toContain('subscriptions.charges.standing.invoiced')
  })
})

describe('SubscriptionsDelivery', () => {
  it.each(['ar', 'en'] as const)('shows an unpaid execution hold as awaiting verification in %s, without a denial or money due', async (locale) => {
    const html = await render('SubscriptionsDelivery.vue', { subscription: {
      ...foundingSubscription, refund: { allowed: false, reason: 'founding_execution_held' },
    } }, locale)
    expect(html).toContain(locale === 'ar' ? 'بانتظار التحقق' : 'Awaiting verification')
    expect(html).toContain(locale === 'ar' ? 'تحقق فريق التشغيل' : 'operations team verifies')
    expect(html).not.toContain(locale === 'ar' ? 'لا استرداد' : 'No refund')
    expect(html).not.toContain('subscriptions.refund.')
    expect(html).not.toContain('subscriptions-refund-due')
    expect(html).not.toContain('<button')
    expect(html).not.toContain('data-tone="success"')
  })

  it.each(['ar', 'en'] as const)('preserves the original refund due date while disbursement awaits verification in %s', async (locale) => {
    const html = await render('SubscriptionsDelivery.vue', { subscription: {
      ...suspendedSubscription, refund: { allowed: false, reason: 'founding_execution_held' },
    } }, locale)
    expect(html).toContain(formatDateTime(suspendedSubscription.refund_due_at).replace(/[\u2066\u2069]/g, ''))
    expect(html).toContain('data-testid="subscriptions-refund-due"')
    expect(html).toContain(locale === 'ar' ? 'موعد الاسترداد الأصلي' : 'Original refund due date')
    expect(html).toContain(locale === 'ar' ? 'صرف الاسترداد معلّق' : 'Refund disbursement is on hold')
    expect(html).toContain(locale === 'ar' ? 'بانتظار التحقق' : 'Awaiting verification')
    expect(html).not.toContain(locale === 'ar' ? 'لا استرداد' : 'No refund')
    expect(html).not.toContain('subscriptions.refund.')
    expect(html).not.toContain('data-tone="success"')
  })

  it.each(['ar', 'en'] as const)('words an aborted execution reason safely in %s', async (locale) => {
    const html = await render('SubscriptionsDelivery.vue', { subscription: {
      ...foundingSubscription, delivery_reason: 'founding_execution_aborted',
    } }, locale)
    expect(html).toContain(locale === 'ar' ? 'توقف تجهيز مساحة العمل' : 'Workspace setup has stopped')
    expect(html).not.toContain('founding_execution_aborted')
    expect(html).not.toContain('subscriptions.delivery.reasons.')
  })

  it('shows the state, the reason of a failure and the refund the server allows', async () => {
    const failed = await render('SubscriptionsDelivery.vue', { subscription: suspendedSubscription })
    expect(failed).toContain('subscriptions.delivery.failed')
    expect(failed).toContain('data-testid="subscriptions-delivery-reason"')
    expect(failed).toContain('subscriptions.refund.notAllowed')
    expect(failed).toContain('subscriptions.refund.reason.after_founding')
    const ended = await render('SubscriptionsDelivery.vue', { subscription: endedSubscription })
    expect(ended).toContain('subscriptions.refund.allowed')
    expect(ended).toContain('subscriptions.refund.reason.payment_on_ended')
  })

  it('words a known delivery reason for the seller, and keeps an unknown one inside the fallback', async () => {
    const known = await render('SubscriptionsDelivery.vue', { subscription: { ...foundingSubscription, delivery_reason: 'workspace_slug_unavailable' } })
    expect(known).toContain('subscriptions.delivery.reasons.workspace_slug_unavailable')
    const unknown = await render('SubscriptionsDelivery.vue', { subscription: { ...foundingSubscription, delivery_reason: 'host_full' } })
    expect(unknown).toContain('subscriptions.delivery.reasons.unknown host_full')
  })

  it('shows the chosen workspace address, only when one was chosen', async () => {
    const chosen = await render('SubscriptionsDelivery.vue', { subscription: { ...foundingSubscription, workspace_slug: 'al-nakheel' } })
    expect(chosen).toContain('data-testid="subscriptions-workspace-slug"')
    expect(chosen).toContain('al-nakheel')
    expect(await render('SubscriptionsDelivery.vue', { subscription: foundingSubscription })).not.toContain('subscriptions-workspace-slug')
    // Once the workspace exists its link says the address.
    expect(await render('SubscriptionsDelivery.vue', { subscription: activeSubscription })).not.toContain('subscriptions-workspace-slug')
  })

  it('says since when a delivery failed and that a refund is due, only when the server says so', async () => {
    const failed = await render('SubscriptionsDelivery.vue', { subscription: suspendedSubscription })
    expect(failed).toContain('data-testid="subscriptions-delivery-failed-since"')
    expect(failed).toContain(formatDateTime(suspendedSubscription.delivery_failed_at).replace(/[\u2066\u2069]/g, ''))
    expect(failed).toContain('data-testid="subscriptions-refund-due"')
    expect(failed).toContain('subscriptions.delivery.refundDue')
    const fine = await render('SubscriptionsDelivery.vue', { subscription: activeSubscription })
    expect(fine).not.toContain('subscriptions-delivery-failed-since')
    expect(fine).not.toContain('subscriptions-refund-due')
  })

  it('shows each line\'s usage and when it was reported, or that none was reported yet', async () => {
    const reported = await render('SubscriptionsDelivery.vue', { subscription: activeSubscription })
    expect(reported).toContain('تطبيق إدارة العملاء')
    expect(reported).toContain('subscriptions.usage.ofLimit 7 10')
    expect(reported).toContain('data-testid="subscriptions-usage-updated"')
    expect(reported).not.toContain('subscriptions.usage.never')
    const never = await render('SubscriptionsDelivery.vue', { subscription: foundingSubscription })
    expect(never).toContain('subscriptions.usage.never')
    expect(never).not.toContain('subscriptions-usage-updated')
    expect(never).not.toContain('تطبيق إدارة العملاء')
  })

  it('links the workspace only when it is an https address', async () => {
    const link = await render('SubscriptionsDelivery.vue', { subscription: activeSubscription })
    expect(link).toContain('href="https://alnakheel.example.test"')
    expect(link).toContain('rel="noopener noreferrer"')
    const plain = await render('SubscriptionsDelivery.vue', { subscription: { ...activeSubscription, workspace_url: 'javascript:alert(1)' } })
    expect(plain).not.toContain('href=')
    expect(plain).toContain('javascript:alert(1)')
    const none = await render('SubscriptionsDelivery.vue', { subscription: foundingSubscription })
    expect(none).not.toContain('subscriptions.delivery.workspace')
  })
})

describe('SubscriptionsForm', () => {
  // A `maxlength` cuts a pasted value silently; the schemas refuse it and say why.
  it('lets a long address or login reach the check instead of cutting it', () => {
    const source = readFileSync(resolve(import.meta.dirname, '../SubscriptionsForm.vue'), 'utf8')
    for (const id of ['subscriptions-workspace-slug', 'subscriptions-admin-login']) {
      const input = source.match(new RegExp(`<UInput [^>]*data-testid="${id}"[^>]*>`))?.[0]
      expect(input, id).toBeDefined()
      expect(input, id).not.toContain('maxlength')
    }
  })
})

describe('SubscriptionsDetails', () => {
  it('lists only the dates the subscription has', async () => {
    const founding = await render('SubscriptionsDetails.vue', { subscription: foundingSubscription })
    expect(founding).toContain('data-testid="subscriptions-date-foundingEnds"')
    expect(founding).toContain('data-testid="subscriptions-date-renewal"')
    for (const absent of ['coveredUntil', 'graceEnds', 'suspensionEnds', 'endedOn']) expect(founding).not.toContain(`subscriptions-date-${absent}`)
    const suspended = await render('SubscriptionsDetails.vue', { subscription: suspendedSubscription })
    expect(suspended).toContain('subscriptions-date-suspensionEnds')
    const ended = await render('SubscriptionsDetails.vue', { subscription: endedSubscription })
    expect(ended).toContain('subscriptions-date-endedOn')
    expect(ended).not.toContain('subscriptions-date-renewal')
  })

  it('names the seller, or says there is none', async () => {
    expect(await render('SubscriptionsDetails.vue', { subscription: foundingSubscription })).toContain('مها الثبيتي')
    expect(await render('SubscriptionsDetails.vue', { subscription: { ...foundingSubscription, seller: null } })).toContain('subscriptions.record.noSeller')
  })
})

describe('SubscriptionsLinesPanel', () => {
  it('shows each line with its quantity, its agreed price and its trial end, and the amount per cycle', async () => {
    const html = await render('SubscriptionsLinesPanel.vue', { subscription: activeSubscription })
    expect(html).toContain('LIWAN-CRM')
    expect(html).toContain('900.00 SAR')
    expect(html).toContain('subscriptions.record.freeUntil')
    expect(html).toContain('31/12/2026')
    expect(html).toContain('data-testid="subscriptions-amount"')
    expect(html).toContain('1300.00 SAR')
  })

  it.each<[string, string[] | undefined, string]>([
    ['the whole application without a choice', undefined, 'wholeApplication'],
    ['the base only for an empty choice', [], 'baseOnly'],
    ['the chosen module keys in LTR isolates', ['hr.expenses', 'hr.payroll'], 'modules'],
  ])('shows %s', async (_name, options, shown) => {
    const { options: _options, ...line } = activeSubscription.lines[1]!
    const html = await render('SubscriptionsLinesPanel.vue', { subscription: { ...activeSubscription, lines: [{ ...line, ...(options && { options }) }] } })
    expect(html).toContain('data-testid="subscriptions-record-line-options-12"')
    for (const key of ['wholeApplication', 'baseOnly', 'modules']) expect(html.includes(`subscriptions.record.${key}`), key).toBe(key === shown)
    expect([...html.matchAll(/<bdi dir="ltr">(hr\.[^<]*)<\/bdi>/g)].map(match => match[1])).toEqual(options ?? [])
  })
})

describe('SubscriptionsLinesEditPanel', () => {
  it('builds the lines update body without an options key on any line', () => {
    const draft = [
      ...subscriptionLinesDraft(activeSubscription),
      { ...newSubscriptionLine(), productId: 23, productName: 'تطبيق المشاريع' },
    ]
    const body = subscriptionLinesBody(draft)
    expect(body).toHaveLength(3)
    for (const line of body) expect('options' in line).toBe(false)
  })
})
