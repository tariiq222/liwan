import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

const section = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('section', [slots.actions?.(), slots.default?.()]) })
const empty = Vue.defineComponent({ setup: () => () => null })
const button = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('button', { ...attrs }, String(attrs.label ?? attrs['aria-label'] ?? '')) })

function render({ canWrite = false, canRequest = false, canUpload = false, demo = false } = {}) {
  const mutation = { isPending: Vue.ref(false), mutateAsync: vi.fn() }
  return renderShared(resolve(import.meta.dirname, '../HelpdeskThread.vue'), {
    ticketId: 4, closed: false, canWrite, canRequest, canUpload, attachmentsReadonly: demo,
    attachments: [{ id: 2, name: 'screen.txt', mimetype: 'text/plain', size: 4, created_at: '' }],
  }, {}, {
    globals: { useMe: () => { throw new Error('HelpdeskThread must use parent-supplied attachment policy') } },
    modules: {
      '@liwan/ui/app/utils/formatDate': { formatDate: (value: string) => value },
      '@/composables/helpdesk/useHelpdesk': {
        useHelpdeskMessages: () => ({ data: Vue.ref({ items: [] }) }),
        useHelpdeskComment: () => mutation,
        useHelpdeskAttachments: () => ({ upload: mutation, remove: mutation }),
      },
    },
    stubs: { SharedRecordSection: section, SharedEmptyState: empty, SharedRichText: empty, SharedStatusBadge: empty, SharedSegmentedControl: empty, UTextarea: empty, UButton: button },
  })
}

describe('helpdesk thread capability gates', () => {
  it('keeps demo replies and sample downloads while hiding file upload', async () => {
    const html = await render({ canWrite: true, demo: true })
    expect(html).toContain('helpdesk-comment-send')
    expect(html).toContain('/attachments/2/download')
    expect(html).not.toContain('helpdesk-file')
    expect(html).not.toContain('helpdesk.attachments.remove')
  })

  it('lets an own requester reply and upload but reserves deletion for agents', async () => {
    const html = await render({ canRequest: true, canUpload: true })
    expect(html).toContain('helpdesk-comment-send')
    expect(html).toContain('helpdesk-file')
    expect(html).not.toContain('helpdesk.attachments.remove')
  })

  it('does not equate reply permission with upload permission', async () => {
    const html = await render({ canRequest: true })
    expect(html).toContain('helpdesk-comment-send')
    expect(html).not.toContain('helpdesk-file')
    expect(html).not.toContain('helpdesk.attachments.remove')
  })

  it('offers attachment removal and uploads to an agent', async () => {
    const html = await render({ canWrite: true })
    expect(html).toContain('helpdesk-file')
    expect(html).toContain('helpdesk.attachments.remove')
  })
})
