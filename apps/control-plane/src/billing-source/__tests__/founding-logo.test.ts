import { createServer, type IncomingMessage, type RequestListener, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createSourceClient } from '../client.js'
import { fetchFoundingLogo, type FoundingLogoResult } from '../founding-logo.js'
import { snapshotOf } from './support.js'

const KEY = `liwan_sk_${'L'.repeat(43)}`
const PATH = '/api/v1/integration/subscriptions/41/logo'
const MAX_BYTES = 512 * 1024
const PNG = Buffer.concat([Buffer.from('89504e470d0a1a0a', 'hex'), Buffer.from('synthetic png body')])
const JPEG = Buffer.concat([Buffer.from('ffd8ffe0', 'hex'), Buffer.from('synthetic jpeg body')])
const SVG = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>')

/** A loopback server that records what reaches it. */
async function listen(answer: () => RequestListener): Promise<{ origin: string; server: Server; requests: IncomingMessage[] }> {
  const requests: IncomingMessage[] = []
  const server = createServer((request, response) => { requests.push(request); answer()(request, response) })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  return { origin: `http://127.0.0.1:${(server.address() as AddressInfo).port}`, server, requests }
}

describe('the founding logo', () => {
  let liwan: Awaited<ReturnType<typeof listen>>
  let stranger: Awaited<ReturnType<typeof listen>>
  let answer: RequestListener
  const output: string[] = []

  beforeAll(async () => {
    liwan = await listen(() => answer)
    stranger = await listen(() => (_request, response) => response.writeHead(200, { 'content-type': 'image/png' }).end(PNG))
  })
  beforeEach(() => {
    answer = image(PNG, 'image/png')
    liwan.requests.length = stranger.requests.length = output.length = 0
    for (const method of ['error', 'log', 'warn', 'info'] as const) vi.spyOn(console, method).mockImplementation((...args: unknown[]) => { output.push(args.map(String).join(' ')) })
  })
  afterEach(() => { vi.restoreAllMocks() })
  afterAll(async () => { for (const { server } of [liwan, stranger]) { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)) } })

  const image = (body: Buffer, type: string, headers: Record<string, string> = {}): RequestListener => (_request, response) => { response.writeHead(200, { 'content-type': type, ...headers }).end(body) }
  const fetchLogo = (address: string | null = `${liwan.origin}${PATH}`, signal?: AbortSignal) => {
    const snapshot = snapshotOf({})
    return fetchFoundingLogo(createSourceClient({ sourceUrl: liwan.origin, key: KEY, signal }), { ...snapshot, company_profile: { ...snapshot.company_profile, logo_url: address } })
  }
  /** The workspace is founded without a logo: a fixed reason, nothing of the key in it or on the console, and no request at the stranger. */
  const skipped = (result: FoundingLogoResult, reason: string) => {
    expect(result).toEqual({ state: 'skipped', reason })
    expect(reason).toMatch(/^[a-z0-9_]{1,40}$/)
    expect(output).toEqual([])
    expect(stranger.requests).toHaveLength(0)
  }

  it.each([['image/png', PNG], ['image/jpeg', JPEG]] as const)('carries a %s as canonical base64, asked once with the key and no cookie', async (contentType, body) => {
    answer = image(body, contentType)
    expect(await fetchLogo()).toEqual({ state: 'fetched', logo: { contentType, dataBase64: body.toString('base64') } })
    expect(liwan.requests).toHaveLength(1)
    const [request] = liwan.requests
    expect([request!.method, request!.url, request!.headers.authorization, request!.headers.cookie]).toEqual(['GET', PATH, `Bearer ${KEY}`, undefined])
  })

  it('says nothing for a customer without a logo, and asks for nothing', async () => {
    expect(await fetchLogo(null)).toEqual({ state: 'none' })
    expect(liwan.requests).toHaveLength(0)
  })

  it('makes no request at all for an address that is not this subscription\'s logo route on the source', async () => {
    const own = `${liwan.origin}${PATH}`
    const addresses = [
      `${stranger.origin}${PATH}`, 'https://cdn.example.com/logos/rowad.png', own.replace('41', '42'), `${liwan.origin}/logo`, `${own}/`, `${own}/../../42/logo`,
      `${own}?size=1`, `${own}?`, `${own}#top`, own.replace('http://', 'http://user:pass@'), own.replace('http://', `http://${new URL(liwan.origin).host}@${new URL(stranger.origin).host}/`),
      own.replace('http:', 'https:'), PATH, `//${new URL(stranger.origin).host}${PATH}`, 'not a url', '',
    ]
    for (const address of addresses) skipped(await fetchLogo(address), 'foreign_address')
    expect(liwan.requests).toHaveLength(0)
  })

  it('never follows a redirect of the source: the stranger it names receives no request', async () => {
    answer = (_request, response) => { response.writeHead(302, { location: `${stranger.origin}${PATH}` }).end() }
    skipped(await fetchLogo(), 'http_302')
    expect(liwan.requests).toHaveLength(1)
  })

  it.each([404, 500])('skips the logo on status %i', async status => {
    answer = (request, response) => { response.writeHead(status, { 'content-type': 'image/png' }).end(`refused ${request.headers.authorization}`) }
    skipped(await fetchLogo(), `http_${status}`)
  })

  it('takes a body of exactly the cap and refuses one byte more, declared', async () => {
    const full = Buffer.concat([PNG, Buffer.alloc(MAX_BYTES - PNG.length)])
    answer = image(full, 'image/png', { 'content-length': String(MAX_BYTES) })
    expect(await fetchLogo()).toMatchObject({ state: 'fetched' })
    let closed: Promise<unknown> = Promise.resolve()
    // Declared past the cap and never sent: only a refusal from the header alone can end this request.
    answer = (_request, response) => {
      closed = new Promise(resolve => response.on('close', resolve))
      response.writeHead(200, { 'content-type': 'image/png', 'content-length': String(MAX_BYTES + 1) })
      response.write(PNG)
    }
    skipped(await fetchLogo(), 'invalid_body')
    await closed
  })

  it('cancels a body that streams past the cap without declaring it', async () => {
    let sent = 0
    let closed: Promise<unknown> = Promise.resolve()
    answer = (_request, response) => {
      closed = new Promise(resolve => response.on('close', resolve))
      response.writeHead(200, { 'content-type': 'image/png' })
      const chunk = Buffer.concat([PNG, Buffer.alloc(64 * 1024 - PNG.length)])
      const more = () => { while (!response.destroyed) { sent += chunk.length; if (!response.write(chunk)) { response.once('drain', more); return } } }
      more()
    }
    skipped(await fetchLogo(), 'invalid_body')
    await closed
    expect(sent).toBeGreaterThan(MAX_BYTES)
  })

  it.each([['image/svg+xml', SVG], ['image/gif', Buffer.from('GIF89a')], ['image/png; charset=utf-8', PNG], ['text/html', PNG], ['constructor', PNG]])('refuses the type %s', async (type, body) => {
    answer = image(body, type)
    skipped(await fetchLogo(), 'unsupported_type')
  })

  it('refuses a body without a type', async () => {
    answer = (_request, response) => { response.writeHead(200).end(PNG) }
    skipped(await fetchLogo(), 'unsupported_type')
  })

  it.each([['a JPEG sent as PNG', JPEG, 'image/png'], ['a PNG sent as JPEG', PNG, 'image/jpeg'], ['an SVG sent as PNG', SVG, 'image/png'], ['a cut signature', PNG.subarray(0, 7), 'image/png'], ['an empty body', Buffer.alloc(0), 'image/jpeg']])('refuses %s', async (_label, body, type) => {
    answer = image(body, type)
    skipped(await fetchLogo(), 'type_mismatch')
  })

  it('gives up after ten seconds, whether the source never answers or never ends', async () => {
    for (const stall of [() => {}, (_request, response) => { response.writeHead(200, { 'content-type': 'image/png' }); response.write(PNG) }] as RequestListener[]) {
      answer = stall
      const timeout = vi.spyOn(AbortSignal, 'timeout').mockImplementation(() => { const soon = new AbortController(); setTimeout(() => soon.abort(new DOMException('timed out', 'TimeoutError')), 50); return soon.signal })
      skipped(await fetchLogo(), 'timeout')
      expect(timeout).toHaveBeenCalledWith(10_000)
      timeout.mockRestore()
    }
  })

  it('names a source that cannot be reached by its class', async () => {
    answer = request => { request.socket.destroy() }
    skipped(await fetchLogo(), 'connect')
  })

  it('does not hide an error that is not the source\'s', async () => {
    await expect(fetchFoundingLogo({ getLogo: async () => { throw new TypeError('a bug') } }, snapshotOf({}))).rejects.toThrow('a bug')
  })
})
