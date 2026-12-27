import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

const badge = Vue.defineComponent({ inheritAttrs: false, props: ['label'], setup: props => () => Vue.h('span', { 'data-badge': props.label }) })
const section = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('section', slots.default?.()) })
const stubs = { SharedStatusBadge: badge, SharedRecordSection: section }
const messages = {
  'crm.opportunities.references.open': 'فتح الرابط', 'crm.opportunities.references.expires': 'ينتهي: {date}',
  'crm.opportunities.references.state.active': 'نشط', 'crm.opportunities.references.state.refused': 'مرفوض',
}
const modules = { '@liwan/ui/app/utils/formatDate': { formatDateTime: (value: string) => value } }
const render = (references: Record<string, unknown>[]) =>
  renderShared(resolve(import.meta.dirname, '../LeadReferences.vue'), { references }, {}, { hydrated: true, messages, stubs, modules })

const reference = { kind: 'workspace', id: 'a', title: 'crm.title.raw', state: 'active', detail: 'خطة أساسية', url: 'https://example.com/a', expires_at: '2026-11-20T09:00:00Z', reported_at: '2026-11-01T09:00:00Z' }

describe('LeadReferences', () => {
  it('shows the title and detail as sent, the state, the expiry and a safe new-tab link', async () => {
    const html = await render([reference])
    expect(html).toContain('crm.title.raw')
    expect(html).toContain('خطة أساسية')
    expect(html).toContain('data-badge="نشط"')
    expect(html).toContain('ينتهي: 2026-11-20T09:00:00Z')
    expect(html).toContain('href="https://example.com/a"')
    expect(html).toContain('target="_blank"')
    expect(html).toContain('rel="noopener noreferrer"')
  })

  it('omits what is missing and links only http(s) addresses', async () => {
    const html = await render([{ ...reference, state: 'refused', detail: null, expires_at: null, url: 'javascript:alert(1)' }])
    expect(html).toContain('data-badge="مرفوض"')
    expect(html).not.toContain('<a')
    expect(html).not.toContain('<time')
  })

  it('renders no card for an empty list', async () => {
    expect(await render([])).not.toContain('<section')
  })
})
