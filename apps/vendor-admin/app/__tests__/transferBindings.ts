import * as Vue from 'vue'
import { vi } from 'vitest'
import { transferReviewBadge } from '../utils/vendorBadges'
import * as vendorTransfers from '../utils/vendorTransfers'

/**
 * What the invoice page resolves for the recorded-transfer sections (the receipt, its download and the review): the harnesses compile the page's
 * script in place and inject every import and auto-import by name, so each page test spreads this next to its other bindings.
 * The signed-in account is account 1, and no receipt download is in flight.
 */
export const transferBindings = {
  ...vendorTransfers, transferReviewBadge,
  useReceiptDownload: () => ({ download: vi.fn(), busyId: Vue.ref(null), failureKey: Vue.ref(null) }),
  useTemplateRef: () => Vue.ref(null),
  useAdminSession: () => ({ me: Vue.ref({ id: 1 }) }),
}
