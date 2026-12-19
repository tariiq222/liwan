import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { useReceiptDownload } from '../useReceiptDownload'

vi.stubGlobal('ref', ref)
afterEach(() => vi.restoreAllMocks())

const ID = '00000000-0000-4000-8000-0000000000aa'

describe('useReceiptDownload', () => {
  it('fetches the receipt as bytes and hands it to the browser as a named download', async () => {
    const raw = vi.fn(async () => ({ _data: new Blob(['%PDF-1']), headers: new Headers({ 'content-disposition': `attachment; filename="receipt-${ID}.pdf"` }) }))
    vi.stubGlobal('$fetch', Object.assign(vi.fn(), { raw }))
    const click = vi.fn()
    const link = { href: '', download: '', click } as unknown as HTMLAnchorElement
    vi.stubGlobal('document', { createElement: () => link })
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: vi.fn() }))
    const { download, busyId, failureKey } = useReceiptDownload()
    await download(ID)
    expect(raw).toHaveBeenCalledWith(`/api/vendor/v1/commercial/receipts/${ID}`, { responseType: 'blob' })
    expect(link.download).toBe(`receipt-${ID}.pdf`)
    expect(click).toHaveBeenCalledOnce()
    expect(busyId.value).toBeNull()
    expect(failureKey.value).toBeNull()
  })

  it('reports a refusal with its own message and downloads nothing', async () => {
    vi.stubGlobal('$fetch', Object.assign(vi.fn(), { raw: vi.fn(async () => { throw { statusCode: 410, data: { code: 'receipt_content_deleted' } } }) }))
    const click = vi.fn()
    vi.stubGlobal('document', { createElement: () => ({ click }) })
    const { download, busyId, failureKey } = useReceiptDownload()
    await download(ID)
    expect(failureKey.value).toBe('vendor.pricing.errors.receipt_content_deleted')
    expect(click).not.toHaveBeenCalled()
    expect(busyId.value).toBeNull()
  })
})
