import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import { renderToString } from 'vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { SALES_LIMITS, type SalesCustomerAnswer, type SalesPublicQuotation } from '@liwan/contracts'
import * as quote from '../../../composables/sales/salesQuote'
import * as companyDay from '../../../utils/companyDay'
import { vueBindings } from '../../../../tests/vueBindings'

// The compiled component with its script's imports supplied by name, so it runs without Nuxt's auto-imports.
function compile(file: string, inline: boolean) {
  const filename = resolve(import.meta.dirname, `../${file}`)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = compileScript(descriptor, { id: file, inlineTemplate: inline }).content
    .replace(/^import\s*\{([^}]*)\}\s*from\s*['"]vue['"];?\s*$/gm, (_, names: string) => `const {${names.replace(/ as /g, ': ')}} = Vue`)
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  return ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
}

const hydrated = Vue.ref(true)
const globals = {
  Vue, ...vueBindings, ...quote, ...companyDay, SALES_LIMITS,
  useI18n: () => ({ locale: Vue.ref('ar'), t: (key: string, params?: Record<string, string>) => params ? `${key} ${Object.values(params).join(' ')}` : key }),
  useHydrated: () => hydrated,
  formatDate: (value: string) => value.slice(0, 10),
  formatCurrency: (amount: number, currency: string) => `${amount.toFixed(2)} ${currency}`,
  SalesOrderLinesPanel: Vue.defineComponent({ props: ['order'], setup: () => () => Vue.h('div') }),
  SalesSignaturePad: Vue.defineComponent({ name: 'SalesSignaturePad', props: ['modelValue', 'disabled', 'method', 'methods', 'signerName'], setup: () => () => Vue.h('canvas') }),
}

function stubs(app: Vue.App) {
  const passthrough = (name: string) => Vue.defineComponent({ name, inheritAttrs: true, setup: (_, { slots }) => () => Vue.h('div', { 'data-stub': name }, [slots.default?.(), slots.description?.()]) })
  const alert = Vue.defineComponent({ props: ['title', 'description'], setup: (props, { attrs, slots }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'] }, [props.title, props.description, slots.description?.(), slots.actions?.()]) })
  const button = Vue.defineComponent({ props: ['label', 'color', 'variant'], setup: (props, { attrs }) => () => Vue.h('button', { ...attrs, 'data-testid': attrs['data-testid'], 'data-color': props.color, 'data-variant': props.variant }, props.label) })
  const confirm = Vue.defineComponent({ props: ['color', 'title'], setup: (props, { attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'] ?? 'inline-confirm', 'data-confirm-color': props.color }, props.title) })
  app.component('SharedPropertyRow', Vue.defineComponent({ props: ['label', 'value'], setup: (props, { slots, attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'] }, [props.label, props.value, slots.default?.()]) }))
  app.component('UAlert', alert)
  app.component('UButton', button)
  app.component('SharedInlineConfirm', confirm)
  for (const name of ['SharedSubCard', 'SharedPropertiesPanel', 'SharedStatusBadge', 'SharedRecordSection', 'UFormField', 'UInput', 'UTextarea']) app.component(name, passthrough(name))
  return app
}

const QUOTE: SalesPublicQuotation = {
  id: 7, number: 'S00007', state: 'sent', expired: false, company_name: 'Liwan', company_contact: { phone: '+966500000000', email: 'sales@liwan.sa' }, company_vat: '300000000000003', company_registry: '1010123456', customer_name: 'Acme', date: '2026-11-14T08:00:00Z', validity_date: '2026-12-14', terms: '', subscription_terms: null,
  currency: { id: 2, name: 'SAR', symbol: 'ر.س' }, amount_untaxed: 0, amount_tax: 0, amount_total: 0, tax_applies: true, lines: [],
  answer_mode: 'accept', signature_methods: 'draw_or_type', answer: null, answered_at: null, signed_by: null, can_accept: true, can_decline: true,
}

async function renderStatus(fields: Partial<SalesPublicQuotation>) {
  const component = new Function(...Object.keys(globals), compile('SalesQuoteStatus.vue', true))(...Object.values(globals))
  return renderToString(stubs(Vue.createSSRApp(component, { quote: { ...QUOTE, ...fields } })))
}

describe('SalesQuoteStatus', () => {
  it('draws nothing while the quotation is open', async () => {
    expect(await renderStatus({})).not.toContain('data-testid')
  })

  it('says what became of a quotation the customer cannot answer', async () => {
    expect(await renderStatus({ expired: true, can_accept: false, can_decline: false })).toContain('sales.quote.states.expired.title')
    expect(await renderStatus({ state: 'cancelled' })).toContain('data-testid="quote-cancelled"')
    expect(await renderStatus({ state: 'confirmed', can_accept: false, can_decline: false })).toContain('sales.quote.states.confirmed.body')
    expect(await renderStatus({ answer_mode: 'none', can_accept: false, can_decline: false })).toContain('data-testid="quote-notOffered"')
  })

  it('shows who signed and when, and says so when acceptance already confirmed the order', async () => {
    const accepted = await renderStatus({ answer: 'accepted', signed_by: 'Mona', answered_at: '2026-11-15T10:00:00Z', can_accept: false, can_decline: false })
    expect(accepted).toContain('sales.quote.states.accepted.title')
    expect(accepted).toContain('sales.quote.signedBy Mona')
    expect(accepted).toContain('sales.quote.answeredOn 2026-11-15')
    expect(await renderStatus({ answer: 'accepted', state: 'confirmed', can_accept: false, can_decline: false })).toContain('sales.quote.states.acceptedConfirmed.body')
    const declined = await renderStatus({ answer: 'declined', answered_at: '2026-11-15T10:00:00Z', can_accept: false, can_decline: false })
    expect(declined).toContain('data-testid="quote-declined"')
    expect(declined).not.toContain('quote-signed-by')
  })

  it('shows a payment next-step callout after acceptance when payment is still pending', async () => {
    const payment = { percent: 100, amount: 90, currency: 'SAR', pay_url: '/pay/order/7?access_token=tok-7', state: 'payable' as const }
    const html = await renderStatus({ answer: 'accepted', signed_by: 'Mona', answered_at: '2026-11-15T10:00:00Z', can_accept: false, can_decline: false, payment })
    expect(html).toContain('data-testid="quote-payment-next-step"')
    expect(html).toContain('sales.quote.paymentNextStep')
    expect(html).toContain('data-testid="quote-go-to-payment"')
    expect(await renderStatus({ answer: 'accepted', state: 'confirmed', can_accept: false, can_decline: false, payment: null })).not.toContain('quote-payment-next-step')
  })
})

async function renderCustomerAnswer(answer: SalesCustomerAnswer) {
  const component = new Function(...Object.keys(globals), compile('SalesCustomerAnswer.vue', true))(...Object.values(globals))
  const app = stubs(Vue.createSSRApp(component, { answer }))
  return renderToString(app)
}

const WAITING: SalesCustomerAnswer = { mode: 'accept_and_sign', acceptance_confirms: true, answer: null, answered_at: null, signed_by: null, signature_method: null, decline_reason: null }

describe('SalesCustomerAnswer', () => {
  it('shows a quotation still waiting with how the customer may answer and what acceptance does', async () => {
    const html = await renderCustomerAnswer(WAITING)
    expect(html).toContain('sales.answer.waiting')
    expect(html).toContain('sales.answer.modes.accept_and_sign')
    expect(html).toContain('sales.answer.orderConfirmed')
    expect(html).not.toContain('sales-answer-at')
    expect(await renderCustomerAnswer({ ...WAITING, acceptance_confirms: false })).toContain('sales.answer.youConfirm')
  })

  it('shows an acceptance with its signer and time, and a decline with its reason or a note that none was given', async () => {
    const accepted = await renderCustomerAnswer({ ...WAITING, answer: 'accepted', answered_at: '2026-11-15T10:00:00Z', signed_by: 'Mona' })
    expect(accepted).toContain('sales.answer.accepted')
    expect(accepted).toContain('sales-answer-signer')
    expect(accepted).toContain('2026-11-15')
    expect(accepted).not.toContain('sales-answer-signature-method')
    expect(await renderCustomerAnswer({ ...WAITING, answer: 'accepted', answered_at: '2026-11-15T10:00:00Z', signed_by: 'Mona', signature_method: 'drawn' })).toContain('sales.answer.signatureMethod.drawn')
    expect(await renderCustomerAnswer({ ...WAITING, answer: 'accepted', answered_at: '2026-11-15T10:00:00Z', signed_by: 'Mona', signature_method: 'typed' })).toContain('sales.answer.signatureMethod.typed')
    expect(accepted).not.toContain('sales.answer.afterAcceptance')
    expect(accepted).not.toContain('sales-answer-reason')
    const declined = await renderCustomerAnswer({ ...WAITING, answer: 'declined', answered_at: '2026-11-15T10:00:00Z', decline_reason: 'Too high' })
    expect(declined).toContain('sales.answer.declined')
    expect(declined).toContain('Too high')
    expect(await renderCustomerAnswer({ ...WAITING, answer: 'declined', answered_at: '2026-11-15T10:00:00Z' })).toContain('sales.answer.noReason')
  })
})

function answerForm(fields: Partial<SalesPublicQuotation> = {}, pending: 'accept' | 'decline' | null = null, error: string | null = null) {
  const component = new Function(...Object.keys(globals), compile('SalesQuoteAnswer.vue', false))(...Object.values(globals))
  const emitted: [string, unknown][] = []
  const props = Vue.reactive({ quote: { ...QUOTE, ...fields }, pending, error })
  const state = component.setup(props, { expose: () => {}, emit: (name: string, payload: unknown) => emitted.push([name, payload]) })
  return { state, emitted, props }
}

describe('SalesQuoteAnswer', () => {
  it('asks once before it accepts when no signature is asked for, and closes the prompt if an error arrives', async () => {
    const { state, emitted, props } = answerForm()
    state.accept()
    expect(emitted).toEqual([])
    expect(state.accepting.value).toBe(true)
    state.confirmAccept()
    expect(emitted).toEqual([['accept', {}]])
    props.error = 'sales.quote.errors.readOnly'
    await Vue.nextTick()
    expect(state.accepting.value).toBe(false)
  })

  it('renders neutral outline on decline and primary color on acceptance confirmation', async () => {
    const component = new Function(...Object.keys(globals), compile('SalesQuoteAnswer.vue', true))(...Object.values(globals))
    const initialHtml = await renderToString(stubs(Vue.createSSRApp(component, { quote: QUOTE, pending: null, error: null })))
    expect(initialHtml).toContain('data-testid="quote-decline"')
    expect(initialHtml).toContain('data-color="neutral"')
    expect(initialHtml).toContain('data-variant="outline"')

    type Node = { type: string; props: Record<string, unknown>; children: Node[]; text?: string; parent?: Node }
    const renderer = Vue.createRenderer<Node, Node>({
      createElement: type => ({ type, props: {}, children: [] }),
      createText: text => ({ type: '#text', props: {}, children: [], text }),
      createComment: text => ({ type: '#comment', props: {}, children: [], text }),
      setText: (node, text) => { node.text = text },
      setElementText: (node, text) => { node.children = [{ type: '#text', props: {}, children: [], text, parent: node }] },
      insert: (child, parent, anchor) => { child.parent = parent; const at = anchor ? parent.children.indexOf(anchor) : -1; if (at < 0) parent.children.push(child); else parent.children.splice(at, 0, child) },
      remove: child => { child.parent?.children.splice(child.parent.children.indexOf(child), 1) },
      patchProp: (node, key, _old, value) => { node.props[key] = value },
      parentNode: node => node.parent ?? null,
      nextSibling: node => node.parent?.children[node.parent.children.indexOf(node) + 1] ?? null,
    })
    const find = (match: (node: Node) => boolean, from: Node): Node | undefined => (match(from) ? from : from.children.map(child => find(match, child)).find(Boolean))

    const root: Node = { type: 'root', props: {}, children: [] }
    const app = stubs(renderer.createApp(component, { quote: QUOTE, pending: null, error: null }))
    app.mount(root)
    const form = find(node => node.type === 'form', root)!
    ;(form.props.onSubmit as (event: { preventDefault: () => void }) => void)({ preventDefault: () => {} })
    await Vue.nextTick()
    const acceptConfirm = find(node => node.props['data-testid'] === 'inline-confirm', root)
    expect(acceptConfirm?.props['data-confirm-color']).toBe('primary')
  })

  it('does not send the confirmed acceptance while another answer is being sent', () => {
    const { state, emitted } = answerForm({}, 'decline')
    state.confirmAccept()
    expect(emitted).toEqual([])
  })

  it('asks for the name and the signature before it accepts, and adapts the missing-signature message to the allowed methods', async () => {
    const { state, emitted } = answerForm({ answer_mode: 'accept_and_sign', signature_methods: 'draw_or_type' })
    state.accept()
    await Vue.nextTick()
    expect(emitted).toEqual([])
    expect(state.nameError.value).toBe('sales.quote.signedByRequired')
    expect(state.signatureError.value).toBe('sales.quote.signatureRequiredDrawOrType')
    state.signedBy.value = '  Mona  '
    state.signature.value = btoa('a'.repeat(48 * 1024 + 1))
    expect(state.nameError.value).toBeUndefined()
    expect(state.signatureError.value).toBe('sales.quote.signatureTooLarge')
    state.accept()
    expect(emitted).toEqual([])
    state.signature.value = 'iVBORw0KGgo='
    expect(state.signatureError.value).toBeUndefined()
    state.signatureMethod.value = 'typed'
    state.accept()
    expect(emitted).toEqual([['accept', { signedBy: 'Mona', signature: 'iVBORw0KGgo=', signatureMethod: 'typed' }]])
    expect(state.accepting.value).toBe(false)

    const drawOnly = answerForm({ answer_mode: 'accept_and_sign', signature_methods: 'draw' })
    drawOnly.state.accept()
    await Vue.nextTick()
    expect(drawOnly.state.signatureError.value).toBe('sales.quote.signatureRequired')
  })

  it('does nothing while an answer is being sent or before the page is live', () => {
    const { state, emitted } = answerForm({}, 'decline')
    state.accept()
    expect(emitted).toEqual([])
    hydrated.value = false
    const early = answerForm()
    early.state.accept()
    expect(early.emitted).toEqual([])
    hydrated.value = true
  })

  it('declines with the trimmed reason, or none when it is blank', () => {
    const { state, emitted } = answerForm()
    state.reason.value = '  Too high  '
    state.decline()
    state.reason.value = '   '
    state.decline()
    expect(emitted).toEqual([['decline', 'Too high'], ['decline', undefined]])
  })
})

describe('SalesOrderLinesPanel', () => {
  async function renderLines(order: Partial<SalesPublicQuotation>) {
    const component = new Function(...Object.keys(globals), compile('SalesOrderLinesPanel.vue', true))(...Object.values(globals))
    return renderToString(stubs(Vue.createSSRApp(component, { order: { ...QUOTE, ...order } })))
  }

  it('renders Western digits in Arabic and hides tax rows when tax_applies is false', async () => {
    const line = { kind: 'product' as const, name: 'Service', quantity: 12, unit: 'ساعة', unit_price: 100, discount_percent: 5, amount_untaxed: 1140, amount_tax: 0, amount_total: 1140 }
    const untaxedHtml = await renderLines({ tax_applies: false, amount_untaxed: 1140, amount_tax: 0, amount_total: 1140, lines: [line] })
    expect(untaxedHtml).toContain('>12<')
    expect(untaxedHtml).toContain('sales.record.discount 5')
    expect(untaxedHtml).not.toMatch(/[\u0660-\u0669]/)
    expect(untaxedHtml).not.toContain('data-testid="sales-untaxed"')
    expect(untaxedHtml).not.toContain('data-testid="sales-tax"')

    const taxedLine = { ...line, amount_tax: 171, amount_total: 1311 }
    const taxedHtml = await renderLines({ tax_applies: true, amount_untaxed: 1140, amount_tax: 171, amount_total: 1311, lines: [taxedLine] })
    expect(taxedHtml).toContain('data-testid="sales-untaxed"')
    expect(taxedHtml).toContain('data-testid="sales-tax"')
  })
})

async function renderDocument(fields: Partial<SalesPublicQuotation>) {
  const component = new Function(...Object.keys(globals), compile('SalesQuoteDocument.vue', true))(...Object.values(globals))
  const app = stubs(Vue.createSSRApp(component, { quote: { ...QUOTE, ...fields } }))
  return renderToString(app)
}

describe('SalesQuoteDocument subscription terms', () => {
  it('shows the agreed cycle and first billing day before acceptance and after expiry', async () => {
    for (const cycle of ['monthly', 'quarterly', 'yearly'] as const) {
      for (const expired of [false, true]) {
        const html = await renderDocument({ subscription_terms: { cycle, founding_ends_on: '2027-01-24' }, expired, can_accept: !expired })
        expect(html).toContain(`sales.subscription.cycle.${cycle}`)
        expect(html).toContain('sales.subscription.cycleLabel')
        expect(html).toContain('sales.subscription.foundingEnds')
        expect(html).toContain('2027-01-24')
        expect(html).toContain('sales.quote.foundingPeriod')
      }
    }
  })

  it('omits subscription details for an ordinary quotation', async () => {
    expect(await renderDocument({ subscription_terms: null })).not.toContain('quote-subscription-terms')
  })
})
