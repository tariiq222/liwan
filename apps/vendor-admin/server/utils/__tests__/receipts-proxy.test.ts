import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RECEIPT_MAX_BYTES } from '@liwan/commercial-contracts'
import { verifyServiceRequest } from '@liwan/commercial-contracts/server'
import proxy from '../../api/vendor/v1/[...path]'
import { at, cookieHeader, json, KEY, send, stubConfig, stubUpstream } from './harness'

const INVOICE = '00000000-0000-4000-8000-000000000001'
const RECEIPT = '00000000-0000-4000-8000-0000000000aa'
const PDF = Buffer.concat([Buffer.from('%PDF-1.7\n'), Buffer.alloc(2048, 7)])
const upload = (bytes: Buffer, type: string | undefined, headers: Record<string, string> = {}) =>
  send(proxy, `/api/vendor/v1/commercial/invoices/${INVOICE}/receipts`, { rawBytes: bytes, headers: { ...cookieHeader(), ...(type ? { 'content-type': type } : {}), ...headers } })

describe('receipt upload through the vendor proxy', () => {
  beforeEach(() => stubConfig())
  afterEach(() => vi.unstubAllGlobals())

  it('passes the raw bytes and the content type, signed over those bytes', async () => {
    const calls = stubUpstream(() => json(201, { id: RECEIPT }))
    expect(await upload(PDF, 'application/pdf')).toMatchObject({ status: 201, body: { id: RECEIPT } })
    const call = at(calls, 0)
    expect(call.url.pathname).toBe(`/v1/commercial/invoices/${INVOICE}/receipts`)
    expect(call.headers['content-type']).toBe('application/pdf')
    expect(Buffer.from(call.bytes!).equals(PDF)).toBe(true)
    // The signature covers the file's own bytes: it verifies over them, and over nothing else.
    const verify = (body: Uint8Array | string) => verifyServiceRequest({ method: call.method, path: `${call.url.pathname}${call.url.search}`, body, key: KEY, headers: call.headers })
    expect(verify(call.bytes!)).toMatchObject({ actor: 7 })
    expect(verify(Buffer.concat([PDF, Buffer.from('x')]))).toBeNull()
    expect(verify('')).toBeNull()
  })

  it('accepts the three receipt types and refuses every other before anything is forwarded', async () => {
    const calls = stubUpstream(() => json(201, {}))
    for (const type of ['application/pdf', 'image/jpeg', 'image/png']) expect((await upload(PDF, type)).status, type).toBe(201)
    const forwarded = calls.length
    for (const type of ['text/html', 'image/svg+xml', 'application/zip', 'application/octet-stream', undefined]) {
      expect(await upload(PDF, type), String(type)).toMatchObject({ status: 415, body: { code: 'unsupported_media_type' } })
    }
    expect(calls).toHaveLength(forwarded)
  })

  it('refuses a file over 5 MB by its length and by what it actually sends', async () => {
    const calls = stubUpstream(() => json(201, {}))
    const big = Buffer.concat([Buffer.from('%PDF-'), Buffer.alloc(RECEIPT_MAX_BYTES, 1)])
    expect(await upload(big, 'application/pdf')).toMatchObject({ status: 413, body: { code: 'payload_too_large' } })
    const exact = Buffer.concat([Buffer.from('%PDF-'), Buffer.alloc(RECEIPT_MAX_BYTES - 5, 1)])
    expect((await upload(exact, 'application/pdf')).status).toBe(201)
    expect(calls).toHaveLength(1)
  })

  it('refuses an empty file, a cross-site request and a missing session', async () => {
    const calls = stubUpstream(() => json(201, {}))
    expect(await upload(Buffer.alloc(0), 'application/pdf')).toMatchObject({ status: 422, body: { code: 'invalid' } })
    expect((await upload(PDF, 'application/pdf', { origin: 'https://evil.example' })).status).toBe(403)
    expect((await upload(PDF, 'application/pdf', { 'sec-fetch-site': 'cross-site' })).status).toBe(403)
    expect((await send(proxy, `/api/vendor/v1/commercial/invoices/${INVOICE}/receipts`, { rawBytes: PDF, headers: { 'content-type': 'application/pdf' } })).status).toBe(401)
    expect(calls).toHaveLength(0)
  })

  it('takes a file only on the receipt route: another route still demands JSON, and the route takes POST only', async () => {
    const calls = stubUpstream(() => json(200, {}))
    expect((await send(proxy, `/api/vendor/v1/commercial/invoices/${INVOICE}/bank-transfer`, { rawBytes: PDF, headers: { ...cookieHeader(), 'content-type': 'application/pdf' } })).status).toBe(415)
    expect((await send(proxy, `/api/vendor/v1/commercial/invoices/${INVOICE}/receipts`, { method: 'GET', headers: cookieHeader() })).status).toBe(405)
    expect((await send(proxy, `/api/vendor/v1/commercial/invoices/${INVOICE}/receipts/x`, { body: {}, headers: cookieHeader() })).status).toBe(404)
    expect(calls).toHaveLength(0)
  })
})

describe('receipt download through the vendor proxy', () => {
  beforeEach(() => stubConfig())
  afterEach(() => vi.unstubAllGlobals())
  const download = (id = RECEIPT) => send(proxy, `/api/vendor/v1/commercial/receipts/${id}`, { method: 'GET', headers: cookieHeader() })

  it('serves the file as an attachment that is never rendered, sniffed or cached', async () => {
    stubUpstream(() => new Response(PDF, { status: 200, headers: { 'content-type': 'application/pdf', 'content-disposition': `attachment; filename="receipt-${RECEIPT}.pdf"` } }))
    const result = await download()
    expect(result.status).toBe(200)
    expect(result.bytes.equals(PDF)).toBe(true)
    expect(result.headers.get('content-type')).toBe('application/pdf')
    expect(result.headers.get('content-disposition')).toBe(`attachment; filename="receipt-${RECEIPT}.pdf"`)
    expect(result.headers.get('x-content-type-options')).toBe('nosniff')
    expect(result.headers.get('cache-control')).toBe('no-store')
    expect(result.headers.get('content-security-policy')).toContain('sandbox')
  })

  it('never lets the upstream turn it into an inline page', async () => {
    stubUpstream(() => new Response('<script>alert(1)</script>', { status: 200, headers: { 'content-type': 'text/html', 'content-disposition': 'inline' } }))
    const result = await download()
    expect(result.headers.get('content-type')).toBe('application/octet-stream')
    expect(result.headers.get('content-disposition')).toBe('attachment; filename="receipt"')
  })

  it('passes a refusal through as JSON and refuses other methods', async () => {
    stubUpstream(() => json(410, { code: 'receipt_content_deleted' }))
    expect(await download()).toMatchObject({ status: 410, body: { code: 'receipt_content_deleted' } })
    stubUpstream(() => json(200, {}))
    expect((await send(proxy, `/api/vendor/v1/commercial/receipts/${RECEIPT}`, { headers: cookieHeader() })).status).toBe(405)
    expect((await download('a/b')).status).toBe(404)
  })
})

describe('the transfer and log routes', () => {
  beforeEach(() => stubConfig())
  afterEach(() => vi.unstubAllGlobals())

  it('forwards the recorded transfer, its review and the process log with their own methods only', async () => {
    const calls = stubUpstream(() => json(200, {}))
    const post = (path: string) => send(proxy, `/api/vendor/v1${path}`, { headers: cookieHeader(), body: { a: 1 } })
    const get = (path: string) => send(proxy, `/api/vendor/v1${path}`, { method: 'GET', headers: cookieHeader() })
    expect((await post(`/commercial/invoices/${INVOICE}/recorded-transfer`)).status).toBe(200)
    expect((await post(`/commercial/invoices/${INVOICE}/transfer-review`)).status).toBe(200)
    expect((await get(`/commercial/customers/${INVOICE}/process-log?page=2`)).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}${c.url.search}`)).toEqual([
      `POST /v1/commercial/invoices/${INVOICE}/recorded-transfer`, `POST /v1/commercial/invoices/${INVOICE}/transfer-review`, `GET /v1/commercial/customers/${INVOICE}/process-log?page=2`])
    expect((await get(`/commercial/invoices/${INVOICE}/recorded-transfer`)).status).toBe(405)
    expect((await get(`/commercial/invoices/${INVOICE}/transfer-review`)).status).toBe(405)
    expect((await post(`/commercial/customers/${INVOICE}/process-log`)).status).toBe(405)
    for (const path of [`/commercial/invoices/${INVOICE}/recorded-transfers`, `/commercial/customers/${INVOICE}/process-log/x`, '/commercial/receipts']) expect((await get(path)).status, path).toBe(404)
    expect(calls).toHaveLength(3)
  })
})

describe('what the control plane receives of an upload', () => {
  beforeEach(() => stubConfig())
  afterEach(() => vi.unstubAllGlobals())

  it('arrives with its own Content-Length, which the control plane requires (411 length_required without it)', async () => {
    const { createServer } = await import('node:http')
    const seen: { length?: string; chunked?: string; size: number }[] = []
    const upstream = createServer((req, res) => {
      let size = 0
      req.on('data', chunk => { size += chunk.length })
      req.on('end', () => { seen.push({ length: req.headers['content-length'], chunked: req.headers['transfer-encoding'], size }); res.writeHead(201, { 'content-type': 'application/json' }); res.end('{"id":"r"}') })
    })
    await new Promise<void>(resolve => upstream.listen(0, '127.0.0.1', resolve))
    try {
      const { port } = upstream.address() as import('node:net').AddressInfo
      stubConfig({ controlUrl: `http://127.0.0.1:${port}` })
      expect(await upload(PDF, 'application/pdf')).toMatchObject({ status: 201 })
      expect(seen).toEqual([{ length: String(PDF.length), chunked: undefined, size: PDF.length }])
    } finally { upstream.closeAllConnections(); await new Promise(resolve => upstream.close(resolve)) }
  })
})
