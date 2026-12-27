import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as formFeedback from '../../utils/formFeedback'
import * as purchaseErrors from '../../composables/purchase/purchaseErrors'

const page = resolve(import.meta.dirname, '../purchase/[id].vue')
const empty = Vue.defineComponent({ render: () => null })
const component = { __esModule: true, default: empty }

/** Renders the order page, runs its PDF action against `failure`, and renders it again with the same state. */
async function renderAfterFailedDownload(failure: Record<string, unknown>) {
  const state: Vue.Ref<unknown>[] = []
  let cursor = 0
  let actions: { label: string; onSelect?: () => void }[] = []
  const mutateAsync = vi.fn().mockRejectedValue(failure)
  const order = { id: 7, number: 'PO-7', state: 'draft', revision: 1, actions: {} }
  const idle = { mutateAsync: vi.fn(), isPending: Vue.ref(false), variables: Vue.ref(undefined) }
  const render = () => {
    cursor = 0
    return renderShared(page, {}, {}, {
      stubs: {
        SharedRecordPage: Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('main', [slots.actions?.(), slots.default?.()]) }),
        SharedRowActions: Vue.defineComponent({ inheritAttrs: false, props: ['actions'], setup: props => () => { actions = props.actions; return null } }),
      },
      globals: {
        ref: (value: unknown) => (state[cursor++] ??= Vue.ref(value)),
        useRoute: () => ({ path: '/purchase/7', params: { id: '7' }, query: {}, hash: '' }),
        useRecordListPaths: () => Vue.ref(['/purchase']),
      },
      modules: {
        '@liwan/contracts': { PURCHASE_LIMITS: { comment: 500 } },
        '@liwan/ui/app/utils/statusTone': { STATUS_COLOR: {} },
        '@/utils/recordListOrigin': { owningListBack: () => '/purchase', recordChildTo: () => '/purchase/7/edit' },
        '@/utils/routePath': { normalizedPath: (path: string) => path },
        '@/utils/formFeedback': formFeedback,
        '@/composables/useApi': { ApiError: class {} },
        '@/components/purchase/PurchaseOrderDetails.vue': component,
        '@/components/purchase/PurchaseOrderLinesPanel.vue': component,
        '@/components/purchase/PurchaseReceivePanel.vue': component,
        '@/components/purchase/purchaseStatus': { PURCHASE_BILLING_TONE: {}, PURCHASE_RECEIPT_TONE: {}, PURCHASE_STATE_TONE: {} },
        '@/composables/purchase/purchaseErrors': purchaseErrors,
        '@/composables/purchase/usePurchasePdf': { usePurchasePdf: () => ({ mutateAsync, isPending: Vue.ref(false) }) },
        '@/composables/purchase/usePurchaseOrders': {
          usePurchaseOrder: () => ({ data: Vue.ref(order), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: () => {} }),
          usePurchaseTransition: () => idle,
          useRejectPurchaseOrder: () => idle,
        },
      },
    })
  }
  await render()
  actions.find(action => action.label === 'purchase.actions.pdf')!.onSelect!()
  await vi.waitFor(() => expect(mutateAsync).toHaveBeenCalled())
  await new Promise(done => setTimeout(done))
  return render()
}

describe('purchase order PDF failure', () => {
  it('does not speak of an unconfirmed save when the download gets no answer', async () => {
    const html = await renderAfterFailedDownload({ status: 0, code: 'network', message: 'no answer' })
    expect(html).toContain('data-testid="purchase-action-error"')
    expect(html).toContain('errors.generic')
    expect(html).not.toContain('errors.saveUncertain')
  })

  it('says the PDF is unavailable when the server says so', async () => {
    const html = await renderAfterFailedDownload({ status: 503, code: 'pdf_unavailable', message: 'unavailable' })
    expect(html).toContain('purchase.errors.pdf_unavailable')
  })
})
