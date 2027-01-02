import { describe, expect, it, vi } from 'vitest'
import { createCrmClient, CrmError, submitRegistrationLead } from '../crm-client.js'

const url = 'https://liwan.example.com'
const key = `liwan_sk_${'k'.repeat(43)}`
const form = { name: 'Sara', company: 'Example Co', email: 'sara@company.example.com', phone: '+966500000001' }

const answering = (status: number, body: unknown = {}) => vi.fn<typeof fetch>(async () => new Response(typeof body === 'string' ? body : JSON.stringify(body), { status }))
const failureOf = async (send: typeof fetch) => submitRegistrationLead(createCrmClient({ url, fetch: send }), key, form).then(() => { throw new Error('expected a failure') }, error => error as CrmError)

describe('demo CRM client', () => {
  it('posts the form to the intake with the key, and returns the lead id of a 202', async () => {
    const send = answering(202, { status: 'received', lead_id: 41 })
    expect(await createCrmClient({ url, fetch: send }).submitLead(key, form)).toBe(41)
    const [target, init] = send.mock.calls[0]!
    expect(target).toBe(`${url}/api/v1/integration/crm/leads/demo`)
    expect(init).toMatchObject({ method: 'POST', redirect: 'manual', body: JSON.stringify(form), headers: { Authorization: `Bearer ${key}` } })
    expect(init!.signal).toBeInstanceOf(AbortSignal)
  })

  it('sends only the four submitted registration fields and never reads tracking or historical text', async () => {
    const send = answering(202, { lead_id: 41 })
    const guarded = Object.defineProperties({ ...form }, {
      message: { get() { throw new Error('old quote read') } },
      page_url: { get() { throw new Error('visitor page read') } },
      source_id: { get() { throw new Error('intake source read') } },
    })
    expect(await submitRegistrationLead(createCrmClient({ url, fetch: send }), key, guarded)).toBe(41)
    expect(JSON.parse(send.mock.calls[0]![1]!.body as string)).toEqual({ name: 'Sara', company: 'Example Co', email: 'sara@company.example.com', phone: '+966500000001' })
  })

  it('sends the structured sales request with its stable id and the original registration identity', async () => {
    const send = answering(202, { lead_id: 41 })
    const sales_request = { id: '00000000-0000-4000-8000-000000000001', company: 'New Co', activity: 'Retail', contact: 'alternate' as const, contact_name: 'Ali', contact_mobile: '+966500000099' }
    const callback = { ...form, sales_request, message: 'old private text', page_url: 'https://demo.example.test/private', state: 'active' }
    expect(await createCrmClient({ url, fetch: send }).submitLead(key, callback)).toBe(41)
    expect(JSON.parse(send.mock.calls[0]![1]!.body as string)).toEqual({ ...form, sales_request })
  })

  it('rejects invalid original identities and malformed structured requests without calling CRM', async () => {
    const send = answering(202, { lead_id: 41 })
    const client = createCrmClient({ url, fetch: send })
    expect(client).not.toHaveProperty('putReference')
    for (const bad of [{ ...form, name: '' }, { ...form, company: '' }, { ...form, phone: '0500000001' }, { ...form, sales_request: { id: 'bad' } }])
      await expect(client.submitLead(key, bad as typeof form)).rejects.toMatchObject({ code: 'invalid_form' })
    expect(send).not.toHaveBeenCalled()
  })

  it('accepts only an explicit review receipt without a lead id', async () => {
    expect(await createCrmClient({ url, fetch: answering(202, { status: 'review' }) }).submitLead(key, form)).toBe('review')
    for (const body of [{ status: 'received' }, {}, { status: 'review', email: 'private@example.test' }])
      await expect(createCrmClient({ url, fetch: answering(202, body) }).submitLead(key, form)).rejects.toMatchObject({ code: 'invalid_body' })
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

  it('probes the key-bound intake with an empty body and accepts only the strict readiness shape', async () => {
    const body = { company_id: 1, intake_id: 2, submission_purpose: 'registration' }
    const send = answering(200, body)
    expect(await createCrmClient({ url, fetch: send }).readiness(key)).toEqual(body)
    expect(send.mock.calls[0]).toEqual([`${url}/api/v1/integration/crm/leads/readiness`, expect.objectContaining({
      method: 'POST', redirect: 'manual', body: '{}', headers: { Authorization: `Bearer ${key}`, Accept: 'application/json', 'Content-Type': 'application/json' },
    })])
    for (const [status, value] of [[202, body], [404, { key }], [200, { ...body, company_id: 0 }], [200, { ...body, intake_id: 1.5 }],
      [200, { ...body, submission_purpose: 'any' }], [200, { ...body, secret: key }], [200, {}], [200, 'bad'], [200, 'x'.repeat(70000)]] as const) {
      const error = await createCrmClient({ url, fetch: answering(status, value) }).readiness(key).catch(error => error as CrmError)
      expect(error).toBeInstanceOf(CrmError)
      expect(JSON.stringify(error)).not.toContain(key)
    }
  })

  it('stops with the worker', async () => {
    const stopped = new AbortController()
    stopped.abort()
    const send = vi.fn<typeof fetch>(async (_url, init) => { init!.signal!.throwIfAborted(); return new Response('{}') })
    await expect(submitRegistrationLead(createCrmClient({ url, fetch: send }), key, form, stopped.signal)).rejects.toMatchObject({ code: 'timeout' })
  })
})
