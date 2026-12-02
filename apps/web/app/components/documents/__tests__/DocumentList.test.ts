import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { recordNumberHeader } from '@liwan/ui/app/utils/recordNumberHeader'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import type { DocumentSummary } from '@liwan/contracts'

const filename = resolve(import.meta.dirname, '../DocumentList.vue')

function makeDoc(overrides: Partial<DocumentSummary> = {}): DocumentSummary {
  return {
    id: 14,
    revision: 1,
    name: 'سياسة الأمن',
    context: null,
    tags: [],
    file_count: 2,
    visibility: 'restricted',
    active: true,
    expiry_date: '2026-12-31',
    write_date: '2026-10-19T00:00:00Z',
    allowed_actions: { update: true, archive: true, restore: false, upload_file: true, manage_access: true },
    ...overrides,
  }
}

async function renderList(documents: DocumentSummary[]) {
  const DataTableStub = Vue.defineComponent({
    inheritAttrs: false,
    props: ['rows', 'columns'],
    setup(props, { slots }) {
      return () => Vue.h('div', { 'data-testid': 'table' }, [
        Vue.h('div', { 'data-testid': 'headers' }, (props.columns as Array<{ id?: string; accessorKey?: string; meta?: { title?: boolean } }>).map(col =>
          Vue.h('span', { 'data-col': col.id ?? col.accessorKey, 'data-title': col.meta?.title ? 'true' : undefined }),
        )),
        ...(props.rows as DocumentSummary[]).map(item => Vue.h('div', { 'data-row': item.id }, [
          Vue.h('span', { 'data-cell': 'record_number' }, slots['record_number-cell']?.({ row: { original: item } })),
          Vue.h('span', { 'data-cell': 'name' }, slots['name-cell']?.({ row: { original: item } })),
          Vue.h('span', { 'data-cell': 'expiry_date' }, slots['expiry_date-cell']?.({ row: { original: item } })),
          Vue.h('div', { 'data-mobile': item.id }, slots['mobile-row']?.({ row: item })),
        ])),
      ])
    },
  })
  return renderShared(filename, { documents, returnTo: '/documents' }, {}, {
    modules: {
      '@liwan/ui/app/utils/recordNumberHeader': { recordNumberHeader },
      '@liwan/ui/app/utils/safeReturnTo': { returnToQuery },
      '@liwan/ui/app/utils/formatDate': { formatDate },
    },
    globals: {
      useRouter: () => ({ push: vi.fn() }),
      useI18n: () => ({ t: (key: string, params?: Record<string, unknown>, plural?: number) => plural !== undefined ? `${key}:${plural}` : params ? `${key}:${JSON.stringify(params)}` : key }),
    },
    stubs: {
      ...DEFAULT_STUBS,
      SharedDataTable: DataTableStub,
      SharedRecordNumber: Vue.defineComponent({ props: ['value'], setup: props => () => Vue.h('span', `#${props.value}`) }),
      SharedStatusBadge: Vue.defineComponent({ props: ['label'], setup: props => () => Vue.h('span', props.label) }),
    },
  })
}

describe('DocumentList', () => {
  it('renders formatted expiry_date in the desktop cell and mobile row, and falls back to em dash when absent', async () => {
    const html = await renderList([
      makeDoc({ id: 14, expiry_date: '2026-12-31', file_count: 2 }),
      makeDoc({ id: 15, expiry_date: null, file_count: 0 }),
    ])
    expect(html).toContain('data-col="record_number"')
    expect(html).toContain('data-col="name" data-title="true"')
    expect(html).toContain('#14')
    expect(html).toContain('31/12/2026')
    expect(html).not.toContain('2026-12-31')
    expect(html).toContain('<span data-cell="expiry_date"><span class="tabular-nums">—</span></span>')
    expect(html).toContain('documents.fileCount:2')
    expect(html).toContain('documents.fileCount:0')
    expect(html).toMatch(/data-mobile="14"[\s\S]*31\/12\/2026/)
  })
})
