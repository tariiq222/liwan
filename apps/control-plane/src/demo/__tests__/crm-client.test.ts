import { describe, expect, it, vi } from 'vitest'
import { createCrmClient, CrmError, submitRegistrationLead } from '../crm-client.js'

const url = 'https://liwan.example.com'
const key = `liwan_sk_${'k'.repeat(43)}`
const form = { name: 'طلب تجربة ليوان' as const, email: 'sara@company.example.com', phone: '+966500000001' }

const answering = (status: number, body: unknown = {}) => vi.fn<typeof fetch>(async () => new Response(typeof body === 'string' ? body : JSON.stringify(body), { status }))
const failureOf = async (send: typeof fetch) => submitRegistrationLead(createCrmClient({ url, fetch: send }), key, form).then(() => { throw new Error('expected a failure') }, error => error as CrmError)

describe('demo CRM client', () => {
  it('posts the form to the intake with the key, and returns the lead id of a 202', async () => {
    const send = answering(202, { status: 'received', lead_id: 41 })
    expect(await createCrmClient({ url, fetch: send }).submitLead(key, form)).toBe(41)
    const [target, init] = send.mock.calls[0]!
    expect(target).toBe(`${url}/api/v1/integration/crm/leads`)
    expect(init).toMatchObject({ method: 'POST', redirect: 'manual', body: JSON.stringify(form), headers: { Authorization: `Bearer ${key}` } })
    expect(init!.signal).toBeInstanceOf(AbortSignal)
  })

  it('registers only contact details with a fixed record title despite extra visitor fields', async () => {
    const send = answering(202, { status: 'received', lead_id: 41 })
    const visitor = { ...form, name: 'Sara', company: 'Example Co', page_url: 'https://site.example.com/demo?private=query', message: 'Private demo content', source_id: 999 }
    expect(await submitRegistrationLead(createCrmClient({ url, fetch: send }), key, visitor)).toBe(41)
    const [target, init] = send.mock.calls[0]!
    expect(target).toBe(`${url}/api/v1/integration/crm/leads`)
    expect(init).toMatchObject({ method: 'POST', redirect: 'manual', headers: { Authorization: `Bearer ${key}` } })
    expect(JSON.parse(init!.body as string)).toEqual({ name: 'طلب تجربة ليوان', email: 'sara@company.example.com', phone: '+966500000001' })
    expect(init!.signal).toBeInstanceOf(AbortSignal)
  })

  it('exports only allowed contact fields for a callback, even with historical visitor content on the object', async () => {
    const send = answering(202, { status: 'received', lead_id: 41 })
    const callback = { name: 'طلب اتصال من تجربة ليوان' as const, email: form.email, phone: form.phone,
      company: 'private company', page_url: 'https://demo.example.test/private', message: 'old private quote', state: 'active' }
    expect(await createCrmClient({ url, fetch: send }).submitLead(key, callback)).toBe(41)
    expect(JSON.parse(send.mock.calls[0]![1]!.body as string)).toEqual({
      name: 'طلب اتصال من تجربة ليوان', email: 'sara@company.example.com', phone: '+966500000001',
    })
  })

  it('never reads unapproved fields from the contact form', async () => {
    const send = answering(202, { lead_id: 41 })
    const guarded = Object.defineProperties({ ...form }, {
      company: { get() { throw new Error('visitor company read') } },
      message: { get() { throw new Error('old quote read') } },
      page_url: { get() { throw new Error('visitor page read') } },
    })
    expect(await createCrmClient({ url, fetch: send }).submitLead(key, guarded)).toBe(41)
    expect(JSON.parse(send.mock.calls[0]![1]!.body as string)).toEqual({
      name: 'طلب تجربة ليوان', email: 'sara@company.example.com', phone: '+966500000001',
    })
  })

  it('cannot send a visitor name or lifecycle reference through the demo CRM client', async () => {
    const send = answering(202, { lead_id: 41 })
    const client = createCrmClient({ url, fetch: send })
    expect(client).not.toHaveProperty('putReference')
    await expect(client.submitLead(key, { ...form, name: 'Visitor name' } as unknown as typeof form)).rejects.toMatchObject({ code: 'invalid_form' })
    expect(send).not.toHaveBeenCalled()
  })

  it('names the field a 422 refused', async () => {
    const error = await failureOf(answering(422, { code: 'invalid', message: 'refused sara@company.example.com', field: 'email' }))
    expect(error).toBeInstanceOf(CrmError)
    expect([error.code, error.field, error.message]).toEqual(['http_422', 'email', 'http_422'])
  })

  it('gives every other answer a fixed class that carries neither the key nor the body', async () => {
    const network = (code: string) => vi.fn<typeof fetch>(async () => { throw Object.assign(new TypeError(`failed ${key}`), { cause: { code } }) })
    for (const [send, code] of [
      [answering(201, { lead_id: 1 }), 'http_201'], [answering(302, {}), 'http_302'], [answering(404, { message: key }), 'http_404'], [answering(429, {}), 'http_429'], [answering(500, key), 'http_500'],
      [answering(202, { lead_id: 0 }), 'invalid_body'], [answering(202, { status: 'received' }), 'invalid_body'], [answering(202, 'not json'), 'invalid_body'], [answering(202, 'x'.repeat(70_000)), 'invalid_body'],
      [network('ENOTFOUND'), 'dns'], [network('CERT_HAS_EXPIRED'), 'tls'], [network('ECONNREFUSED'), 'connect'], [network('UND_ERR_HEADERS_TIMEOUT'), 'timeout'],
    ] as const) {
      const error = await failureOf(send)
      expect(error.code).toBe(code)
      expect(`${error.message} ${JSON.stringify(error)} ${error.stack}`).not.toContain(key)
    }
  })

  it('stops with the worker', async () => {
    const stopped = new AbortController()
    stopped.abort()
    const send = vi.fn<typeof fetch>(async (_url, init) => { init!.signal!.throwIfAborted(); return new Response('{}') })
    await expect(submitRegistrationLead(createCrmClient({ url, fetch: send }), key, form, stopped.signal)).rejects.toMatchObject({ code: 'timeout' })
  })
})
