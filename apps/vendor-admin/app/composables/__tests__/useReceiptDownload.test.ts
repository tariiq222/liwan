import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { useReceiptDownload } from '../useReceiptDownload'

vi.stubGlobal('ref', ref)
afterEach(() => vi.restoreAllMocks())

const ID = '00000000-0000-4000-8000-0000000000aa'

describe('useReceiptDownload', () => {
  it('fetches the receipt as bytes and hands it to the browser as a named download', async () => {
    vi.stubGlobal('useSessionEnded', () => vi.fn())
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

  // What a real fetch with responseType 'blob' throws: the error body is a Blob, not parsed JSON.
  const blobError = (status: number, code: string) => ({ statusCode: status, response: { status, _data: new Blob([JSON.stringify({ code })], { type: 'application/json' }) } })

  it('reads the code out of a Blob error body and shows the right message, downloading nothing', async () => {
    vi.stubGlobal('useSessionEnded', () => vi.fn())
    vi.stubGlobal('$fetch', Object.assign(vi.fn(), { raw: vi.fn(async () => { throw blobError(410, 'receipt_content_deleted') }) }))
    const click = vi.fn()
    vi.stubGlobal('document', { createElement: () => ({ click }) })
    const { download, busyId, failureKey } = useReceiptDownload()
    await download(ID)
    expect(failureKey.value).toBe('vendor.commercialErrors.receipt_content_deleted')
    expect(click).not.toHaveBeenCalled()
    expect(busyId.value).toBeNull()
  })

  it('ends the session on a 401, as every other call does, and says nothing of a deleted file', async () => {
    const ended = vi.fn()
    vi.stubGlobal('useSessionEnded', () => ended)
    vi.stubGlobal('$fetch', Object.assign(vi.fn(), { raw: vi.fn(async () => { throw blobError(401, 'unauthorized') }) }))
    const { download, failureKey } = useReceiptDownload()
    await download(ID)
    expect(ended).toHaveBeenCalledOnce()
    expect(failureKey.value).toBe('vendor.commercialErrors.unauthorized')
  })

  it('falls back to the generic message when the error body is not JSON', async () => {
    vi.stubGlobal('useSessionEnded', () => vi.fn())
    vi.stubGlobal('$fetch', Object.assign(vi.fn(), { raw: vi.fn(async () => { throw { statusCode: 502, response: { status: 502, _data: new Blob(['<html>']) } } }) }))
    const { download, failureKey } = useReceiptDownload()
    await download(ID)
    expect(failureKey.value).toBe('vendor.commercialErrors.generic')
  })
})
