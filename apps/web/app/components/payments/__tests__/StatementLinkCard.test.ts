import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

const issued = { customer_id: 5, issued_at: '2026-10-31T10:15:00Z', path: '/pay/statement/3?access_token=tok-3', can_issue: true }
const withheld = { ...issued, path: null, can_issue: false }
const nothing = Vue.defineComponent({ inheritAttrs: false, render: () => null })
const section = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const button = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('button', String(attrs.label)) })

function render(link: object, writable = true) {
  const t = (key: string) => key
  const state = {
    shown: Vue.ref(true), writable: Vue.ref(writable),
    query: { data: Vue.ref(link), error: Vue.ref(null), isLoading: Vue.ref(false), isError: Vue.ref(false) },
    write: { mutateAsync: vi.fn(), isPending: Vue.ref(false) },
  }
  return renderShared(resolve(import.meta.dirname, '../StatementLinkCard.vue'), { customerId: 5 }, {}, {
    hydrated: true,
    globals: { useI18n: () => ({ t, locale: Vue.ref('ar') }), useToast: () => ({ add: vi.fn() }), ref: Vue.ref, computed: Vue.computed },
    modules: {
      '@/composables/paymentLinks': { paymentLinkUrl: vi.fn() },
      '@/composables/useStatementLink': { useStatementLink: () => state, statementLinkErrorKey: () => null },
      '@/composables/paymentPay': { formatPayDateTime: (value: string) => value },
      '@/composables/useApi': { ApiError: Error },
    },
    stubs: { SharedRecordSection: section, SharedInlineConfirm: nothing, SharedLoadingSkeleton: nothing, UAlert: nothing, UButton: button },
  })
}

const offered = (html: string) => ['copy', 'rotate', 'revoke', 'issue'].filter(action => html.includes(`>payments.statementLink.${action}<`))

describe('StatementLinkCard', () => {
  it('offers to copy, replace and withdraw a link whose address it may show', async () => {
    const html = await render(issued)
    expect(offered(html)).toEqual(['copy', 'rotate', 'revoke'])
    expect(html).toContain('payments.statementLink.issuedAt')
    expect(html).not.toContain('payments.statementLink.addressHidden')
  })

  it('offers only to withdraw a link whose address is withheld, and says why', async () => {
    const html = await render(withheld)
    expect(offered(html)).toEqual(['revoke'])
    expect(html).toContain('payments.statementLink.addressHidden')
    expect(offered(await render(withheld, false))).toEqual([])
  })

  it('offers to issue a link only while there is none, and not to who may only withdraw, as right after a withdrawal', async () => {
    const none = { ...issued, issued_at: null, path: null }
    expect(offered(await render(none))).toEqual(['issue'])
    const html = await render({ ...none, can_issue: false })
    expect(offered(html)).toEqual([])
    expect(html).toContain('payments.statementLink.none')
  })
})
