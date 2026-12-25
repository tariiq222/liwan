import { describe, expect, it } from 'vitest'
import { CustomerListSchema, CustomerPickListSchema, CustomerSchema, TrackingHistoryPageSchema } from '@liwan/contracts'
import { handleCustomers } from '../../../../e2e/customers-mock-routes.mjs'

// The customers mock answers the pick list in the contract's shape, so the pickers cannot drift from the server.
async function pick(query = '', cookie = ''): Promise<{ status: number; body: unknown }> {
  let answer: { status: number; body: unknown } | undefined
  const url = new URL(`http://mock.example.test/api/v1/customers/pick${query}`)
  const handled = await handleCustomers(
    { method: 'GET', headers: { cookie } },
    {},
    url.pathname,
    url,
    { json: (_res: unknown, status: number, payload: unknown) => { answer = { status, body: payload } }, readBody: async () => '{}' },
  )
  expect(handled).toBe(true)
  return answer as { status: number; body: unknown }
}

describe('customers pick mock', () => {
  it('lists the active customers with their kind and the last four digits of the phone only', async () => {
    const all = CustomerPickListSchema.parse((await pick()).body)
    expect(all.items.map(item => item.id)).toEqual([1, 2, 3])
    expect(all.items[1]).toEqual({ id: 2, name: 'مؤسسة النخيل', is_company: true, phone_last4: '0002' })
  })

  it('searches by name and pages with limit and offset', async () => {
    expect(CustomerPickListSchema.parse((await pick('?q=النخيل')).body).items.map(item => item.id)).toEqual([2])
    const page = CustomerPickListSchema.parse((await pick('?limit=1&offset=1')).body)
    expect(page).toMatchObject({ total: 3 })
    expect(page.items.map(item => item.id)).toEqual([2])
  })

  it('answers a read-only session, which keeps customers.read', async () => {
    expect((await pick('', 'mock_caps=reader')).status).toBe(200)
  })
})

// The mock answers the identity keys of a commercial party as the contract names them, and refuses what the server refuses.
async function send(method: string, path: string, body?: object): Promise<{ status: number; body: unknown }> {
  let answer: { status: number; body: unknown } | undefined
  const url = new URL(`http://mock.example.test${path}`)
  const handled = await handleCustomers(
    { method, headers: { cookie: '' } },
    {},
    url.pathname,
    url,
    { json: (_res: unknown, status: number, payload: unknown) => { answer = { status, body: payload } }, readBody: async () => JSON.stringify(body ?? {}) },
  )
  expect(handled).toBe(true)
  return answer as { status: number; body: unknown }
}

describe('customers mock identity', () => {
  it('answers every customer with the identity keys, filled for the seeded company', async () => {
    const person = CustomerSchema.parse((await send('GET', '/api/v1/customers/1')).body)
    expect(person).toMatchObject({ external_ref: null, has_logo: false, address: { street: null, country: null } })
    const company = CustomerSchema.parse((await send('GET', '/api/v1/customers/2')).body)
    expect(company).toMatchObject({ external_ref: 'CUS-0002', has_logo: true, address: { city: 'جدة', country: { id: 191 } } })
  })

  it('edits the identity, keeping the address keys it was not given, and removes the logo', async () => {
    const edited = CustomerSchema.parse((await send('PATCH', '/api/v1/customers/2', { legal_name: ' ', address: { city: 'الرياض', country_id: 63 }, logo: null })).body)
    expect(edited).toMatchObject({ legal_name: null, has_logo: false, address: { street: 'طريق الملك فهد', city: 'الرياض', country: { id: 63 } } })
  })

  it('refuses a used reference, an unknown country, an unknown address key and the identity of a contact on their field', async () => {
    expect((await send('PATCH', '/api/v1/customers/1', { external_ref: 'CUS-0002' })).body).toMatchObject({ code: 'invalid', field: 'external_ref' })
    expect((await send('PATCH', '/api/v1/customers/1', { address: { country_id: 999 } })).body).toMatchObject({ field: 'address.country_id' })
    expect((await send('PATCH', '/api/v1/customers/1', { address: { floor: '2' } })).body).toMatchObject({ code: 'unknown_field' })
    expect((await send('PATCH', '/api/v1/customers/4', { tax_number: '1' })).body).toMatchObject({ code: 'invalid', field: 'tax_number' })
  })
})

describe('customers mock responsible employee', () => {
  it('answers a strict list and filters it by owner, including nobody', async () => {
    const ids = async (query: string) => CustomerListSchema.parse((await send('GET', `/api/v1/customers${query}`)).body).items.map(item => item.id)
    expect(await ids('')).toEqual([1, 2, 3])
    expect(await ids('?owner_id=5')).toEqual([1])
    expect(await ids('?owner_id=none')).toEqual([2])
  })

  it('changes and clears the owner, records each change newest first, and refuses an unknown user', async () => {
    expect((await send('PATCH', '/api/v1/customers/3', { owner_id: 99 })).body).toMatchObject({ code: 'invalid', field: 'owner_id' })
    expect(CustomerSchema.parse((await send('PATCH', '/api/v1/customers/3', { owner_id: 5 })).body).owner?.user_id).toBe(5)
    expect(CustomerSchema.parse((await send('PATCH', '/api/v1/customers/3', { owner_id: null })).body).owner).toBeNull()
    const page = TrackingHistoryPageSchema.parse((await send('GET', '/api/v1/customers/3/history?limit=1')).body)
    expect(page.total).toBe(2)
    expect(page.items[0]?.changes[0]).toMatchObject({ old: 'نورة الحربي', new: '', old_id: 5, new_id: null })
  })
})
