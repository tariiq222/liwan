import { afterEach, describe, expect, it, vi } from 'vitest'
import { usePurchasePdf } from '../usePurchasePdf'

const saveBlob = vi.hoisted(() => vi.fn())
vi.mock('../../../utils/saveBlob', () => ({ saveBlob }))
vi.mock('@tanstack/vue-query', () => ({ useMutation: (options: unknown) => options }))
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })

describe('purchase order PDF', () => {
  it('downloads through the session API and saves the server filename', async () => {
    const blob = new Blob(['pdf'])
    const $download = vi.fn().mockResolvedValue({ blob, filename: 'PO-7.pdf' })
    vi.stubGlobal('useApi', () => ({ $download }))
    const mutation = usePurchasePdf() as unknown as { mutationFn: (args: { id: number; locale: string }) => Promise<void> }
    await mutation.mutationFn({ id: 7, locale: 'en' })
    expect($download).toHaveBeenCalledWith('/api/v1/purchase/orders/7/pdf', { query: { lang: 'en' } })
    expect(saveBlob).toHaveBeenCalledWith(blob, 'PO-7.pdf')
  })

  it('saves under a fallback name when the server names no file', async () => {
    const blob = new Blob(['pdf'])
    vi.stubGlobal('useApi', () => ({ $download: vi.fn().mockResolvedValue({ blob, filename: null }) }))
    const mutation = usePurchasePdf() as unknown as { mutationFn: (args: { id: number; locale: string }) => Promise<void> }
    await mutation.mutationFn({ id: 7, locale: 'en' })
    expect(saveBlob).toHaveBeenCalledWith(blob, 'purchase-order.pdf')
  })

  it('keeps a refused PDF in the action error flow without saving a file', async () => {
    const failure = new Error('pdf unavailable')
    vi.stubGlobal('useApi', () => ({ $download: vi.fn().mockRejectedValue(failure) }))
    const mutation = usePurchasePdf() as unknown as { mutationFn: (args: { id: number; locale: string }) => Promise<void> }
    await expect(mutation.mutationFn({ id: 7, locale: 'ar' })).rejects.toBe(failure)
    expect(saveBlob).not.toHaveBeenCalled()
  })
})
