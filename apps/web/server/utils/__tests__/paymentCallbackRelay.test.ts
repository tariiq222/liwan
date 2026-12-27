import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const forward = vi.hoisted(() => vi.fn())
const h3 = vi.hoisted(() => ({ sendWebResponse: vi.fn(), sendRedirect: vi.fn(), deleteCookie: vi.fn(), setResponseHeader: vi.fn() }))
vi.mock('../publicApi', () => ({ forwardPublicApi: forward }))
vi.mock('../tenantTransport', () => ({
  boundedTenantBody: async (event: { body?: Buffer }) => event.body,
  withTenantBody: async (_event: unknown, scope: unknown, run: () => unknown) => { expect(scope).toBe('public'); return run() },
  withTenantResponse: async (_event: unknown, _scope: unknown, run: () => unknown) => run(),
}))
vi.mock('h3', async importOriginal => ({ ...await importOriginal<typeof import('h3')>(), ...h3 }))

beforeEach(() => {
  forward.mockReset().mockResolvedValue(new Response('', { status: 200 }))
  for (const fn of Object.values(h3)) fn.mockClear()
  vi.stubGlobal('defineEventHandler', (handler: unknown) => handler)
  vi.stubGlobal('useRuntimeConfig', () => ({ odooUrl: 'http://guard:8080' }))
})
afterEach(() => vi.unstubAllGlobals())

async function relay(code: string, kind: string, { method = 'POST', query = '', cookie, body }: { method?: string; query?: string; cookie?: string; body?: Buffer } = {}) {
  const { default: handler } = await import('../../routes/payment/[code]/[kind]')
  const event = { path: `/payment/${code}/${kind}${query}`, method, body, context: { params: { code, kind } }, node: { req: { headers: cookie ? { cookie } : {} }, res: {} } }
  return { event, result: await (handler as (event: unknown) => Promise<unknown>)(event) }
}

describe('gateway callback relay', () => {
  it('relays a webhook unchanged to the Odoo dispatch route and answers what Odoo answers', async () => {
    const body = Buffer.from('{"obj":{}}')
    const { event } = await relay('paymob', 'webhook', { query: '?hmac=abc', body })
    expect(forward).toHaveBeenCalledExactlyOnceWith(event, 'http://guard:8080', '/api/v1/public/payments/hooks/paymob/webhook?hmac=abc', { method: 'POST', body })
    expect(h3.sendWebResponse).toHaveBeenCalledTimes(1)
    expect(h3.sendRedirect).not.toHaveBeenCalled()
  })

  it.each(['invoice', 'order'])('sends a returning payer to the status page of the %s they were paying', async (kind) => {
    forward.mockResolvedValue(new Response(null, { status: 204 }))
    await relay('paymob', 'return', { method: 'GET', query: '?success=true', cookie: `liwan_pay_return=${kind}.7.tok_en-1` })
    expect(h3.sendRedirect).toHaveBeenCalledWith(expect.anything(), `/pay/${kind}/7/status?access_token=tok_en-1`, 303)
    expect(h3.deleteCookie).toHaveBeenCalledWith(expect.anything(), 'liwan_pay_return', { path: '/payment' })
  })

  it('sends a payer who paid from a statement portal back to that invoice in it', async () => {
    forward.mockResolvedValue(new Response(null, { status: 204 }))
    await relay('paymob', 'return', { method: 'GET', cookie: 'liwan_pay_return=statement.3.tok_en-1.7' })
    expect(h3.sendRedirect).toHaveBeenCalledWith(expect.anything(), '/pay/statement/3/invoices/7?access_token=tok_en-1&returned=1', 303)
  })

  it('sends a payer without a valid return cookie to the generic page', async () => {
    forward.mockResolvedValue(new Response(null, { status: 204 }))
    for (const cookie of [undefined, 'liwan_pay_return=7', 'liwan_pay_return=7.tok_en', 'liwan_pay_return=refund.7.tok_en', 'liwan_pay_return=order.7.tok%3Bevil']) {
      h3.sendRedirect.mockClear()
      await relay('paymob', 'return', { method: 'GET', cookie })
      expect(h3.sendRedirect).toHaveBeenCalledWith(expect.anything(), '/pay/returned', 303)
    }
  })

  it('still sends the payer to the status page when Odoo refuses the return', async () => {
    forward.mockResolvedValue(new Response('', { status: 403 }))
    await relay('paymob', 'return', { method: 'GET', cookie: 'liwan_pay_return=invoice.7.tok' })
    expect(h3.sendWebResponse).not.toHaveBeenCalled()
    expect(h3.sendRedirect).toHaveBeenCalledWith(expect.anything(), '/pay/invoice/7/status?access_token=tok', 303)
  })

  it('refuses unknown kinds, malformed codes and wrong methods before reaching Odoo', async () => {
    await expect(relay('paymob', 'refund')).rejects.toMatchObject({ statusCode: 404 })
    await expect(relay('Pay-Mob', 'webhook')).rejects.toMatchObject({ statusCode: 404 })
    await expect(relay('paymob', 'webhook', { method: 'GET' })).rejects.toMatchObject({ statusCode: 405 })
    await expect(relay('paymob', 'return', { method: 'POST' })).rejects.toMatchObject({ statusCode: 405 })
    expect(forward).not.toHaveBeenCalled()
  })
})
