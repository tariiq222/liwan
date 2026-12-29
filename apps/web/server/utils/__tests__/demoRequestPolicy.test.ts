import { IncomingMessage, ServerResponse } from 'node:http'
import { Socket } from 'node:net'
import { createEvent } from 'h3'
import { afterEach, expect, it, vi } from 'vitest'

const demo = { host: 'demo-abcdef123456.example.test', tenantId: 'demo_abcdef123456', database: 'liwan_demo_abcdef123456', filestore: 'liwan_demo_abcdef123456' }
const event = () => {
  const request = new IncomingMessage(new Socket())
  request.url = '/api/v1/tasks'
  request.method = 'POST'
  request.headers = { 'content-type': 'application/json' }
  return createEvent(request, new ServerResponse(request))
}

afterEach(() => { vi.doUnmock('../apiSessionBudget'); vi.restoreAllMocks(); vi.resetModules() })

it('allocates no demo budgets at import or for ordinary workspace requests', async () => {
  vi.resetModules()
  const real = await import('../apiSessionBudget')
  const created = vi.fn(real.createKeyedBudget)
  vi.doMock('../apiSessionBudget', () => ({ createKeyedBudget: created }))
  const { assertDemoRequestAllowed } = await import('../demoRequestPolicy')
  expect(created).not.toHaveBeenCalled()
  assertDemoRequestAllowed(event(), null)
  assertDemoRequestAllowed(event(), { host: 'ordinary.example.test', tenantId: 'ordinary', database: 'ordinary_db', filestore: 'ordinary_db' })
  expect(created).not.toHaveBeenCalled()
})

it('retains the same demo write budget across distinct request events', async () => {
  vi.resetModules()
  const { assertDemoRequestAllowed } = await import('../demoRequestPolicy')
  for (let i = 0; i < 60; i++) expect(() => assertDemoRequestAllowed(event(), demo)).not.toThrow()
  expect(() => assertDemoRequestAllowed(event(), demo)).toThrow(expect.objectContaining({ statusCode: 429, data: expect.objectContaining({ code: 'rate_limited' }) }))
})
