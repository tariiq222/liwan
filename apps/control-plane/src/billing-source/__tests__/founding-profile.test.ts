import { spawnSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { sharedOnboardingRequestSchema } from '@liwan/commercial-contracts'
import { describe, expect, it } from 'vitest'
import { onboardingIdentity, provisionAdmin } from '../../shared/onboarding.js'
import type { SubscriptionSnapshot } from '../../events/catalogue.js'
import type { FoundingPayload } from '../../shared/founding-payload.js'
import { foundingInput, type FoundingInput } from '../founding-profile.js'
import { snapshotOf } from './support.js'

const TEAM = { name: 'فريق ليوان', login: 'team@liwan.example.com' }
const BASE = snapshotOf({})

type Change = { company?: Partial<SubscriptionSnapshot['company_profile']>; address?: Partial<NonNullable<SubscriptionSnapshot['company_profile']['address']>> | null; admin?: Partial<SubscriptionSnapshot['admin']>; slug?: string | null }
/** The fixture snapshot with parts replaced; not parsed again, so a value the wire could carry is never tidied here. */
function snapshotWith({ company, address, admin, slug }: Change): SubscriptionSnapshot {
  const profile = { ...BASE.company_profile, ...company }
  return { ...BASE, company_profile: { ...profile, address: address === null ? null : { ...profile.address!, ...address } }, admin: { ...BASE.admin, ...admin }, ...(slug === undefined ? {} : { workspace_slug: slug }) }
}
function built(change: Change): FoundingInput {
  const result = foundingInput(snapshotWith(change), TEAM)
  if ('held' in result) throw new Error(`held: ${result.held}`)
  return result
}

const GATE = fileURLToPath(new URL('../../../../../tools/shared_saas_lifecycle/', import.meta.url))
/** The real request check of the effect gate, and the digest's encoding, over a list of requests on standard input. */
const GATE_SCRIPT = `
import json, sys
from effect_schema import SchemaError, odoo_effect

def verdict(request):
    try:
        odoo_effect(request)
        json.dumps(request['founding'], ensure_ascii=False).encode()
    except (SchemaError, UnicodeEncodeError):
        return 'refused'
    return 'passed'

print(json.dumps([verdict(request) for request in json.load(sys.stdin)]))
`
function gateVerdicts(requests: unknown[]): string[] {
  const { status, stdout, stderr } = spawnSync('python3', ['-B', '-c', GATE_SCRIPT], { cwd: GATE, input: JSON.stringify(requests), encoding: 'utf8', timeout: 60_000 })
  expect(stderr).toBe('')
  expect(status).toBe(0)
  return JSON.parse(stdout) as string[]
}

const sha256 = (text: string) => createHash('sha256').update(text).digest('hex')
/** The provision request the control plane sends for this input, as `odoo-adapter.ts` builds it. */
function provisionRequest(input: FoundingInput['input'], payload: FoundingPayload) {
  const requestId = randomUUID()
  const request = sharedOnboardingRequestSchema.parse({ ...input, slug: input.slug ?? 'generated-address', request_id: requestId, catalog_version: '1.0', catalog_tier: 'core' })
  const identity = onboardingIdentity(request, 'example.test')
  const effect = {
    action: 'apply', businessKey: JSON.stringify(['shared-v1', identity.slug, 'provision', 'initial']), payloadDigest: sha256('job'), controlTenantId: requestId, attemptId: randomUUID(), fence: 1,
    admin: provisionAdmin(request), companyName: request.name, host: identity.host, founding: payload,
    job: {
      schemaVersion: 1, requestId, operation: 'provision', foundingSha256: sha256('founding'), binding: { tenantId: identity.slug, database: identity.database, filestore: identity.database, registryRevision: 1 },
      catalog: { version: '1.0', tier: 'core', sourceSha256: sha256('catalog') }, policy: { schema_version: 1, channel: 'control_plane', modules: ['liwan_core'], features: {} },
    },
  }
  return { ...effect, foundingExecution: {
    binding: { subscription_id: BASE.id, source_revision: BASE.revision, job_id: randomUUID(), request_id: requestId, control_tenant_id: effect.controlTenantId,
      attempt_id: effect.attemptId, fence: effect.fence, payload_digest: effect.payloadDigest, founding_digest: effect.job.foundingSha256,
      database: identity.database, filestore: identity.database, host: identity.host },
    grant: { execution_id: randomUUID(), generation: 1, deadline_at: null },
  } }
}

describe('foundingInput', () => {
  it('builds the onboarding request and the payload from a complete snapshot', () => {
    expect(foundingInput(snapshotWith({ slug: 'Rowad' }), TEAM)).toEqual({
      input: { name: 'شركة الرواد للتجارة', admin_name: 'سارة العتيبي', admin_login: 'sara@rowad.example.sa', slug: 'rowad', reason: 'Found the workspace of Liwan subscription 41' },
      payload: {
        supportAccount: TEAM,
        profile: { legalName: 'شركة الرواد للتجارة المحدودة', taxNumber: '300000000000003', commercialRegistration: '1010000000', street: 'طريق الملك فهد 100', city: 'الرياض', zip: '12211', phone: '+966500000001', email: 'info@rowad.example.sa' },
      },
      dropped: [],
    })
  })

  it('leaves the address to the request id when the seller chose none', () => {
    for (const slug of [undefined, null]) expect(built({ slug }).input.slug).toBeNull()
  })

  it('names nothing as dropped for a value the customer does not have, and sends no empty profile', () => {
    const empty = { legal_name: null, tax_number: null, commercial_registration: null, phone: null, email: null }
    expect(built({ company: empty, address: null })).toMatchObject({ payload: { supportAccount: TEAM }, dropped: [] })
    expect(built({ company: empty, address: null }).payload).not.toHaveProperty('profile')
    expect(built({ address: { country_code: null } }).input.name).toBe(BASE.company_profile.name)
  })

  it.each<[string, Change, string]>([
    ['a blank company name', { company: { name: '  ' } }, 'company_name_invalid'],
    ['a company name over 200', { company: { name: 'x'.repeat(201) } }, 'company_name_invalid'],
    ['a company name on two lines', { company: { name: 'Rowad\nTrading' } }, 'company_name_invalid'],
    ['a company name with a lone surrogate', { company: { name: 'Rowad \ud83d' } }, 'company_name_invalid'],
    ['a login that is not an email', { admin: { login: 'sara' } }, 'admin_login_invalid'],
    ['a login with a line break', { admin: { login: 'sara@rowad.example.sa\n' } }, 'admin_login_invalid'],
    ['a login over 100', { admin: { login: `${'s'.repeat(89)}@example.com` } }, 'admin_login_invalid'],
    ['the team\'s login', { admin: { login: TEAM.login } }, 'admin_login_is_team'],
    ['the team\'s login in capitals', { admin: { login: 'Team@Liwan.Example.com' } }, 'admin_login_is_team'],
    ['another country', { address: { country_code: 'AE' } }, 'country_unsupported'],
    ['an address of another shape', { slug: 'ro wad' }, 'workspace_slug_invalid'],
    ['a reserved address', { slug: 'admin' }, 'workspace_slug_invalid'],
    ['an empty address', { slug: '' }, 'workspace_slug_invalid'],
  ])('holds %s', (_label, change, held) => {
    expect(foundingInput(snapshotWith(change), TEAM)).toEqual({ held })
  })

  it('founds under the company\'s name when the administrator\'s cannot be sent, and names it', () => {
    for (const name of [' ', 'x'.repeat(121), 'Sara\nOtaibi', 'Sara \udc00']) expect(built({ admin: { name } })).toMatchObject({ input: { admin_name: BASE.company_profile.name }, dropped: ['adminName'] })
    const { input } = built({ company: { name: `${'x'.repeat(119)}😀 Trading` }, admin: { name: '' } })
    expect(input.admin_name).toBe('x'.repeat(119))
  })
})

/** Values of an optional text field the workspace is founded without. `gate` is false for the one the gate itself would let through. */
const BAD_TEXT: { label: string; value: string; gate?: false }[] = [
  { label: 'empty', value: '' }, { label: 'blank', value: '   ', gate: false }, { label: 'over 255', value: 'ش'.repeat(256) },
  { label: 'a line break', value: 'King Fahd Road\nBuilding 7' }, { label: 'a trailing line break', value: 'Riyadh\n' }, { label: 'a tab', value: 'King\tFahd' },
  { label: 'a NUL', value: 'a\u0000b' }, { label: 'a DEL', value: 'a\u007fb' }, { label: 'a C1 control', value: 'a\u0085b', gate: false },
  { label: 'a lone high surrogate', value: 'a\ud83d' }, { label: 'a lone low surrogate', value: '\ude00a' },
]
const TEXT_FIELDS: { field: keyof NonNullable<FoundingPayload['profile']>; change: (value: string) => Change }[] = [
  { field: 'legalName', change: legal_name => ({ company: { legal_name } }) }, { field: 'taxNumber', change: tax_number => ({ company: { tax_number } }) },
  { field: 'commercialRegistration', change: commercial_registration => ({ company: { commercial_registration } }) }, { field: 'phone', change: phone => ({ company: { phone } }) },
  { field: 'street', change: street => ({ address: { street } }) }, { field: 'city', change: city => ({ address: { city } }) }, { field: 'zip', change: postal_code => ({ address: { postal_code } }) },
  { field: 'email', change: email => ({ company: { email } }) },
]
const BAD_EMAILS = ['info', 'info@rowad', 'info@@rowad.example.sa', 'in fo@rowad.example.sa', 'info@.example.sa', 'info@rowad..sa', ' info@rowad.example.sa', `${'i'.repeat(244)}@example.com`]
const BAD = [
  ...TEXT_FIELDS.flatMap(({ field, change }) => BAD_TEXT.map(({ label, value, gate }) => ({ field, label, value, change: change(value), refusedByGate: field === 'email' || gate !== false }))),
  ...BAD_EMAILS.map(email => ({ field: 'email' as const, label: email, value: email, change: { company: { email } }, refusedByGate: true })),
]

describe('foundingInput against the effect gate', () => {
  it('requires the source execution proof to name the same physical request', () => {
    const { input, payload } = built({}), request = provisionRequest(input, payload)
    const { foundingExecution, ...unproven } = request
    const mismatched = { ...request, foundingExecution: { ...foundingExecution, binding: { ...foundingExecution.binding, attempt_id: randomUUID() } } }
    expect(gateVerdicts([request, unproven, mismatched])).toEqual(['passed', 'refused', 'refused'])
  })

  it.each(BAD)('drops $field ($label) and names it', ({ field, change }) => {
    const { payload, dropped } = built(change)
    expect(dropped).toEqual([field])
    expect(payload.profile).not.toHaveProperty(field)
  })

  it('has every request it builds from a bad value accepted, and the same values sent as they are refused', () => {
    const complete = built({})
    expect(gateVerdicts(BAD.map(({ change }) => { const { input, payload } = built(change); return provisionRequest(input, payload) }))).toEqual(BAD.map(() => 'passed'))
    const raw = BAD.map(({ field, value }) => provisionRequest(complete.input, { ...complete.payload, profile: { ...complete.payload.profile, [field]: value } }))
    expect(gateVerdicts(raw)).toEqual(BAD.map(({ refusedByGate }) => refusedByGate ? 'refused' : 'passed'))
  }, 120_000)

  it('has the request accepted at every limit and with every stand-in', () => {
    const wide = '😀'.repeat(255)
    const accepted: Change[] = [
      {}, { slug: 'rowad' }, { address: null }, { company: { name: 'x'.repeat(200), legal_name: wide, phone: 'x'.repeat(255) }, address: { street: wide } },
      { admin: { name: 'x'.repeat(120), login: `${'s'.repeat(88)}@example.com` } }, { admin: { name: 'Sara\nOtaibi' } }, { company: { name: `${'x'.repeat(119)}😀 Trading` }, admin: { name: '' } },
      { admin: { login: 'Sara@Rowad.Example.SA' } }, { company: { name: '  Rowad  ' } },
    ]
    const requests = accepted.map(change => { const result = built(change); expect(result.dropped.filter(name => name !== 'adminName')).toEqual([]); return provisionRequest(result.input, result.payload) })
    const { input, payload } = built({})
    const logo = { contentType: 'image/png' as const, dataBase64: Buffer.alloc(512 * 1024, 1).toString('base64') }
    expect(gateVerdicts([...requests, provisionRequest(input, { ...payload, logo })])).toEqual([...requests.map(() => 'passed'), 'passed'])
  }, 120_000)

  it('is held where the gate refuses the team\'s login as the administrator\'s', () => {
    const { input, payload } = built({})
    expect(gateVerdicts([provisionRequest({ ...input, admin_login: 'Team@Liwan.Example.com' }, payload)])).toEqual(['refused'])
  }, 60_000)
})
