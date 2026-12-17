import type { FinanceApprovalDetail } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref, watch } from 'vue'
import { renderToString } from 'vue/server-renderer'
import FinanceApprovalPanel from '../FinanceApprovalPanel.vue'

const mutateAsync = vi.hoisted(() => vi.fn())

vi.mock('@/composables/useApi', () => import('../../../composables/useApi'))
vi.mock('@/utils/listFormat', () => import('../../../utils/listFormat'))
vi.mock('@/composables/finance/useFinanceApprovals', () => ({
  useFinanceDocumentApprovalAction: () => ({ mutateAsync, isPending: ref(false) }),
}))

const pendingApproval: FinanceApprovalDetail = {
  required: true,
  status: 'pending',
  frozen: true,
  request_id: 14,
  revision: 2,
  document_revision: 3,
  allowed_actions: ['approve', 'reject', 'withdraw'],
  blocked_actions: [],
  steps: [
    {
      sequence: 1,
      name: 'مراجعة المالية',
      resolver: 'finance_reviewers',
      resolver_label: 'مراجعو المالية',
      reviewers: [{ id: 7, user_id: 7, name: 'سارة' }],
      status: 'pending',
    },
  ],
  events: [
    {
      id: 101,
      kind: 'submitted',
      actor: { id: 4, user_id: 4, name: 'أحمد' },
      comment: '',
      cycle: 1,
      created_at: '2026-12-16T08:00:00Z',
    },
  ],
  cycle: 1,
  process_revision: 1,
}

afterEach(() => {
  mutateAsync.mockReset()
  vi.unstubAllGlobals()
})

async function renderPanel(approval: FinanceApprovalDetail) {
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('watch', watch)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, te: () => true }))

  const app = createSSRApp(FinanceApprovalPanel, {
    family: 'invoices',
    recordId: 12,
    approval,
  })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('SharedRecordSection', pass)
    .component('SharedSubCard', pass)
    .component('SharedPersonAvatar', pass)
    .component('SharedInlineConfirm', pass)
    .component('UFormField', pass)
    .component('UTextarea', pass)
    .component('SharedStatusBadge', defineComponent({ props: ['label'], setup: p => () => h('span', p.label) }))
    .component('UAlert', defineComponent({ props: ['title'], setup: (p, { slots }) => () => h('div', [p.title, slots.description?.()]) }))
    .component('UButton', defineComponent({ props: ['label', 'disabled'], setup: p => () => h('button', { disabled: p.disabled }, p.label) }))
  return await renderToString(app)
}

describe('FinanceApprovalPanel', () => {
  it('hides itself completely when approval is not required and has no history or actions', async () => {
    const html = await renderPanel({
      ...pendingApproval,
      required: false,
      status: 'not_required',
      frozen: false,
      request_id: null,
      revision: null,
      allowed_actions: [],
      blocked_actions: [],
      steps: null,
      events: null,
    })
    expect(html).toBe('<!---->')
  })

  it('shows status, frozen notice, stages, events and server-allowed actions', async () => {
    const html = await renderPanel(pendingApproval)
    expect(html).toContain('finance.approval.status.pending')
    expect(html).toContain('finance.approval.frozenBadge')
    expect(html).toContain('finance.approval.frozenNotice')
    expect(html).toContain('مراجعة المالية')
    expect(html).toContain('finance.approval.actions.approve')
    expect(html).toContain('finance.approval.actions.reject')
    expect(html).toContain('finance.approval.actions.withdraw')
    expect(html).not.toContain('finance.approval.actions.submit')
  })

  it('uses the approved-draft release label when status is approved and withdraw is allowed', async () => {
    const html = await renderPanel({
      ...pendingApproval,
      status: 'approved',
      allowed_actions: ['withdraw'],
    })
    expect(html).toContain('finance.approval.status.approved')
    expect(html).toContain('finance.approval.actions.releaseApproved')
  })

  it('shows blocked action notice and restricted hint when steps are hidden', async () => {
    const html = await renderPanel({
      ...pendingApproval,
      allowed_actions: ['reject'],
      blocked_actions: [{ action: 'approve', reason: 'segregation_violation' }],
      steps: null,
      events: null,
    })
    expect(html).toContain('finance.actionBlocked.segregation_violation')
    expect(html).toContain('finance.approval.steps.restricted')
  })
})
