import { resolve } from 'node:path'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import * as companyDay from '../../../utils/companyDay'

const panel = Vue.defineComponent({ props: ['title'], setup: (props, { slots }) => () => Vue.h('section', [props.title, slots.default?.()]) })
const row = Vue.defineComponent({ props: ['label', 'value'], setup: (props, { slots }) => () => Vue.h('div', [props.label, slots.default?.() ?? props.value]) })

const order = { customer: { name: 'أروى' }, salesperson: null, source: 'staff', date: '2026-12-28T21:55:00Z', validity_date: '2027-01-27', currency: { name: 'SAR' }, terms: '' }

describe('SalesOrderDetails dates', () => {
  const originalTimezone = process.env.TZ
  afterAll(() => {
    if (originalTimezone === undefined) delete process.env.TZ
    else process.env.TZ = originalTimezone
  })
  beforeAll(() => { process.env.TZ = 'UTC' })

  // The server render and the browser can run in different zones; both must show the company's day.
  it('shows the company day of the document whatever zone renders it', async () => {
    const html = await renderShared(resolve(import.meta.dirname, '../SalesOrderDetails.vue'), { order }, {}, {
      stubs: { SharedPropertiesPanel: panel, SharedPropertyRow: row },
      modules: { '@liwan/ui/app/utils/formatDate': formatDate, '@/utils/companyDay': companyDay },
    })
    expect(html).toContain('29/12/2026')
    expect(html).not.toContain('28/12/2026')
  })
})
