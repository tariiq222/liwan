import { createSSRApp, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  FinanceFiscalPositionDetailSchema,
  FinanceInvoiceTaxPreviewSchema,
} from '@liwan/contracts'
import {
  fiscalPositionKeys,
  useArchiveFiscalPosition,
  useCreateFiscalPosition,
  usePatchFiscalPosition,
} from '../useFiscalPositions'
import { financeInvoiceKeys, useFinanceInvoiceTaxPreview } from '../useFinanceInvoices'
import { financePartnerKeys } from '../useFinancePartners'

const DETAIL = FinanceFiscalPositionDetailSchema.parse({
  id: 8,
  name: 'Manual zone',
  active: true,
  company: { id: 3, name: 'شركة المثال' },
  auto_apply: false,
  protected: false,
  revision: 4,
  mappings: [{ source: { id: 1, name: 'VAT 15%' }, destination: { id: 2, name: 'Zero 0%' }, protected: false }],
  member_taxes: [],
})

function stubSession(api: ReturnType<typeof vi.fn>) {
  const me = ref({ id: 7, company: { id: 3 } })
  vi.stubGlobal('useApi', () => ({ $api: api }))
  vi.stubGlobal('useMe', () => ({ me }))
  vi.stubGlobal('useNuxtApp', () => ({ $financeIdentityGeneration: ref(0) }))
}

describe('useFiscalPositions', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('creates, patches, and archives with strict schemas and invalidates dependent finance caches', async () => {
    const archived = { ...DETAIL, active: false, revision: 5 }
    const api = vi.fn()
      .mockResolvedValueOnce(DETAIL)
      .mockResolvedValueOnce({ ...DETAIL, revision: 5 })
      .mockResolvedValueOnce(archived)
    stubSession(api)
    const client = new QueryClient()
    client.setQueryData(financePartnerKeys.all, { items: [], total: 0 })
    client.setQueryData(financeInvoiceKeys.all, { items: [], total: 0 })

    const app = createSSRApp({
      async setup() {
        const createMutation = useCreateFiscalPosition()
        const patchMutation = usePatchFiscalPosition()
        const archiveMutation = useArchiveFiscalPosition()
        await createMutation.mutateAsync({
          name: 'Manual zone',
          mappings: [{ source_tax_id: 1, destination_tax_id: 2 }],
        })
        await patchMutation.mutateAsync({
          id: 8,
          patch: { revision: 4, name: 'Manual zone' },
        })
        await archiveMutation.mutateAsync({
          id: 8,
          revision: 5,
          archive: true,
        })
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    await renderToString(app)
    expect(api).toHaveBeenNthCalledWith(1, '/api/v1/finance/fiscal-positions', {
      method: 'POST',
      body: { name: 'Manual zone', mappings: [{ source_tax_id: 1, destination_tax_id: 2 }] },
      schema: FinanceFiscalPositionDetailSchema,
    })
    expect(api).toHaveBeenNthCalledWith(2, '/api/v1/finance/fiscal-positions/8', {
      method: 'PATCH',
      body: { revision: 4, name: 'Manual zone' },
      schema: FinanceFiscalPositionDetailSchema,
    })
    expect(api).toHaveBeenNthCalledWith(3, '/api/v1/finance/fiscal-positions/8/archive', {
      method: 'POST',
      body: { revision: 5 },
      schema: FinanceFiscalPositionDetailSchema,
    })
    expect(client.getQueryData(fiscalPositionKeys.detail(8, '7:3:0'))).toEqual(archived)
    expect(client.getQueryState(financePartnerKeys.all)?.isInvalidated).toBe(true)
    expect(client.getQueryState(financeInvoiceKeys.all)?.isInvalidated).toBe(true)
    client.clear()
  })

  it('calls POST /invoices/tax-preview with the scoped payload and parses strict preview schema', async () => {
    const preview = FinanceInvoiceTaxPreviewSchema.parse({
      fiscal_position: { id: 2, name: 'التصدير والخارج' },
      lines: [{ taxes: [{ id: 30, name: 'Import Goods 0% (8B)', withholding: null }], untaxed: 1000, tax: 0, total: 1000 }],
      currency: 'SAR',
      withholding: { mode: 'suggest', applicable: false, options: [], missing_line_indexes: [] },
    })
    const api = vi.fn().mockResolvedValue(preview)
    stubSession(api)
    const client = new QueryClient()
    let resolved: unknown
    const req = {
      move_type: 'in_invoice' as const,
      partner_id: 9,
      lines: [{ quantity: 1, price_unit: 1000, discount: 0, purchase_nature: 'goods' as const }],
    }

    const app = createSSRApp({
      async setup() {
        const query = useFinanceInvoiceTaxPreview(() => req, true)
        resolved = await query.refetch()
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    await renderToString(app)
    expect(api).toHaveBeenCalledWith('/api/v1/finance/invoices/tax-preview', expect.objectContaining({
      method: 'POST',
      body: req,
      schema: FinanceInvoiceTaxPreviewSchema,
    }))
    expect((resolved as { data?: unknown })?.data).toEqual(preview)
    client.clear()
  })
})
