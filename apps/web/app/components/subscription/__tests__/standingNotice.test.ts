import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { payPath } from '../../../utils/cardPayment'
import { changeRequestTo, formatSubscriptionMoney } from '../../../utils/subscription'
import { contactIsPrimary, subscriptionStanding } from '../../../utils/subscriptionStanding'

const filename = resolve(import.meta.dirname, '../StandingNotice.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const transpile = (source: string) => ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (source: string) => source.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
const script = stripImports(compileScript(descriptor, { id: 'standing-notice' }).content).replace('export default', 'return')
const render = new Function('Vue', transpile(compileTemplate({ source: descriptor.template!.content, filename, id: 'standing-notice', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } }).code))(Vue)

const money = { currency: 'SAR', exponent: 2, minor: 345_000 }
const invoice = { id: 'inv-1', order_id: 'order-1', kind: 'renewal', status: 'issued', total: money, period_start: '2027-01-15', due_at: '2027-01-14T21:00:00.000Z' }
const TRIAL_END = '2027-01-14T21:00:00.000Z'
const NOW = new Date('2027-01-10T08:00:00.000Z')

async function html(sub: { state: string; trial_ends_at: string | null; first_invoice_void_on?: string | null; used_period_unpaid?: boolean }, invoices: typeof invoice[] | null, props: Partial<{ canPay: boolean; canRequest: boolean; canExport: boolean; underReview: boolean }> = {}) {
  const standing = subscriptionStanding({ sub, invoices, underReview: props.underReview ?? false, now: NOW })!
  const bindings = {
    riyadhDayText: (value: string) => `date:${value}`, contactIsPrimary, payPath, changeRequestTo, formatSubscriptionMoney, computed: Vue.computed,
    useI18n: () => ({ t: (key: string, named?: Record<string, unknown>) => (named ? `${key}|${named.voidOn ?? ''}|${named.amount ?? ''}` : key), locale: Vue.ref('en') }),
    _defineComponent: Vue.defineComponent,
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const app = Vue.createSSRApp(Vue.defineComponent({ props: component.props, setup: (p: any, ctx: any) => ({ ...component.setup(p, ctx) }), render }), { standing, canPay: props.canPay ?? true, canRequest: props.canRequest ?? true, canExport: props.canExport ?? true })
  for (const name of ['UAlert', 'UButton']) app.component(name, Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', { 'data-component': name, 'data-testid': attrs['data-testid'] as string | undefined, 'data-to': attrs.to as string | undefined, 'data-kind': attrs['data-kind'] as string | undefined }, [attrs.title as string, slots.description?.(), slots.default?.(), slots.actions?.()]) }))
  return renderToString(app)
}

describe('the notice of where the subscription stands', () => {
  it('first invoice open: the amount, the pay action to its order and a link to the invoice', async () => {
    const out = await html({ state: 'trialing', trial_ends_at: TRIAL_END }, [invoice])
    expect(out).toContain('subscription.standing.invoice.title'); expect(out).toContain('data-to="/subscription/pay/order-1"'); expect(out).toContain('data-to="/subscription/invoices/inv-1"')
  })
  it('stopped for the first invoice: the void day, pay, and export', async () => {
    const out = await html({ state: 'suspended', trial_ends_at: TRIAL_END, first_invoice_void_on: '2027-02-14' }, [invoice])
    expect(out).toContain('subscription.standing.stoppedFirst.title'); expect(out).toContain('date:2027-02-14'); expect(out).toContain('data-testid="standing-pay"'); expect(out).toContain('data-to="/settings/system/export"')
  })
  it('owing for a used period: the notice names the debt and pays it', async () => {
    const out = await html({ state: 'active', trial_ends_at: null, used_period_unpaid: true }, [invoice])
    expect(out).toContain('subscription.standing.usedPeriod.title'); expect(out).toContain('data-testid="standing-pay"'); expect(out).toContain('data-to="/subscription/pay/order-1"')
  })
  it('works while read-only: the pay action is there for a manager of a stopped workspace', async () => {
    expect(await html({ state: 'suspended', trial_ends_at: null }, [invoice])).toContain('data-testid="standing-pay"')
  })
  it('a reader who cannot pay is told whom to ask and gets no pay button', async () => {
    const out = await html({ state: 'suspended', trial_ends_at: TRIAL_END }, [invoice], { canPay: false })
    expect(out).not.toContain('data-testid="standing-pay"'); expect(out).toContain('subscription.standing.askManager')
  })
  it('ended: the way back is sales and the data can be exported; no pay button', async () => {
    const out = await html({ state: 'cancelled', trial_ends_at: null }, [])
    expect(out).toContain('subscription.standing.ended.title'); expect(out).toContain('data-to="/subscription/requests/new"'); expect(out).toContain('data-to="/settings/system/export"'); expect(out).not.toContain('standing-pay')
  })
  it('hides export from an account that may not export and sales from one that may not ask', async () => {
    const out = await html({ state: 'cancelled', trial_ends_at: null }, [], { canExport: false, canRequest: false })
    expect(out).not.toContain('standing-export'); expect(out).not.toContain('standing-contact')
  })
  it('a transfer under review asks nothing of the customer but offers the invoice', async () => {
    const out = await html({ state: 'trialing', trial_ends_at: TRIAL_END }, [invoice], { underReview: true })
    expect(out).toContain('subscription.standing.review.title'); expect(out).not.toContain('standing-pay'); expect(out).toContain('data-testid="standing-invoice"')
  })
})
