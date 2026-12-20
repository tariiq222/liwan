import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { catalogApplicationsFromSolution } from '../commercial/catalog.js'
import { compileEntitlements } from '../commercial/entitlements.js'
import { AI_ENTITLEMENT_KEYS } from '../commercial/ai-topup.js'
import type { CatalogRelease } from '../commercial/types.js'

const read = (name: string) => JSON.parse(readFileSync(new URL(`../../../../deploy/catalog/solutions/${name}`, import.meta.url), 'utf8'))
const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
/** The AI limits every input must set (owner decision 2026-11-06, W8); the compiler refuses one that omits any.
 * `ai.setup.monthly` is not among them: the AI addon replaced it with `ai.assist.monthly` (migration 19.0.1.8.0). */
const AI_LIMITS = { 'ai.messages.monthly': 500, 'ai.tokens.monthly': 2500000, 'ai.assist.monthly': 100,
  'ai.tool_calls.per_run': 8, 'ai.output_tokens.per_run': 2000 }

/** Release 1 composition (owner decisions 2026-11-06 and 2026-11-14): the always-included set, which holds the
 *  Saudi integrations and the nine sold applications. */
const INCLUDED = ['tasks.enabled', 'chat.enabled', 'meetings.enabled', 'ai.enabled', 'integrations.enabled']
const SOLD = ['crm.enabled', 'inbox.enabled', 'hr.enabled', 'finance.enabled', 'pmo.enabled', 'appointments.enabled', 'sales.enabled', 'helpdesk.enabled', 'telephony.enabled']
/** Every key of one sold application (the keys of the catalog tier), used to prove a purchase opens only its own. */
const KEYS_OF: Record<string, string[]> = {
  people: ['hr.enabled', 'hr.recruitment', 'hr.shifts', 'hr.onboarding', 'hr.offboarding', 'hr.assets', 'hr.warnings', 'hr.insurance', 'hr.payroll', 'hr.expenses', 'hr.custody'],
  finance: ['finance.enabled', 'purchase.enabled'],
  projects: ['pmo.enabled', 'pmo.change_control', 'pmo.baselines', 'pmo.evm'],
}

function releaseOf(name = 'platform_v5.json'): CatalogRelease {
  return { id: id(1), version: name, source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64), applications: catalogApplicationsFromSolution(read(name), name) }
}

function compile(apps: string[], limits: Record<string, number | null> = AI_LIMITS) {
  return compileEntitlements({ release: releaseOf(), apps, quantities: { users: 3, storage_mb: 5120, extra_branches: null }, limits })
}
const features = (apps: string[]) => compile(apps).features

describe('release 1 catalog composition (platform_v5)', () => {
  it('sells CRM, customer messages, HR, finance, projects, appointments, sales, helpdesk and telephony', () => {
    const sold = releaseOf().applications.filter(app => app.sellable).map(app => app.id)
    expect(sold).toEqual(['crm', 'inbox', 'projects', 'people', 'finance', 'appointments', 'sales', 'helpdesk', 'telephony'])
  })

  it('keeps the Saudi integrations in the always-included core tier, never sold and never an application of its own', () => {
    const apps = releaseOf().applications
    expect(apps.find(app => app.id === 'core')?.modules).toContain('liwan_integrations_sa')
    expect(apps.find(app => app.id === 'core')?.features.map(feature => feature.key)).toContain('integrations.enabled')
    expect(apps.map(app => app.id)).not.toContain('integrations')
  })

  it('keeps tasks and chat in the core tier and drops their own tiers', () => {
    const apps = releaseOf().applications
    expect(apps.find(app => app.id === 'core')?.modules).toContain('liwan_tasks')
    expect(apps.find(app => app.id === 'core')?.modules).toContain('liwan_chat')
    expect(apps.map(app => app.id)).not.toContain('tasks')
    expect(apps.map(app => app.id)).not.toContain('messaging')
  })

  it('installs the whole release in every tenant while locking the unsold applications', () => {
    const all = releaseOf().applications.flatMap(app => app.modules).sort()
    expect(compile([]).modules).toEqual(all)
  })
})

describe('release 1 entitlement boundaries', () => {
  it('compiles the derived AI keys closed, demands none of them, and refuses an input that sets one', () => {
    for (const key of AI_ENTITLEMENT_KEYS) expect(features([])[key], key).toBe(0)
    // AI_LIMITS carries none of them and compiles: nobody is ever asked for a derived value.
    expect(Object.keys(AI_LIMITS).filter(k => AI_ENTITLEMENT_KEYS.includes(k))).toEqual([])
    for (const key of AI_ENTITLEMENT_KEYS)
      expect(() => compile([], { ...AI_LIMITS, [key]: 5 }), key).toThrow(expect.objectContaining({ code: 'platform_limit_derived' }))
  })

  it('opens the included set and closes everything unsold for a customer that buys nothing', () => {
    const open = features([])
    for (const key of INCLUDED) expect(open[key], key).toBe(true)
    for (const key of SOLD) expect(open[key], key).toBe(false)
  })

  it('opens CRM alone when only CRM is bought', () => {
    const open = features(['crm'])
    expect(open['crm.enabled']).toBe(true)
    for (const key of SOLD.filter(k => k !== 'crm.enabled')) expect(open[key], key).toBe(false)
    for (const key of INCLUDED) expect(open[key], key).toBe(true)
  })

  it('keeps the payment gateway open in core, so a messages-only customer can check out', () => {
    // Owner decision (A6): connecting the tenant's own gateway is free. The catalog and order routes of `liwan_inbox` need
    // `payments.enabled`, so locking it would close the WhatsApp catalog checkout for the one app that sells.
    const messagesOnly = features(['inbox'])
    expect(messagesOnly['payments.enabled']).toBe(true)
    expect(messagesOnly['inbox.enabled']).toBe(true)
    // It is free, not for sale: no tier sells it.
    expect(releaseOf().applications.filter(app => app.sellable).map(app => app.id)).not.toContain('payments')
  })

  it('still keeps an empty purchase away from the sold applications', () => {
    for (const key of SOLD) expect(features([])[key], key).toBe(false)
  })

  it.each(['people', 'finance', 'projects'])('opens %s alone when only it is bought', (app) => {
    const open = features([app])
    const own = new Set(KEYS_OF[app])
    for (const key of [...SOLD, ...Object.values(KEYS_OF).flat()].filter(k => !own.has(k))) expect(open[key], key).toBe(false)
    for (const key of KEYS_OF[app]!) expect(open[key], key).toBe(true)
    for (const key of INCLUDED) expect(open[key], key).toBe(true)
  })

  it.each([['appointments', 'appointments.enabled'], ['sales', 'sales.enabled'], ['helpdesk', 'helpdesk.enabled'], ['telephony', 'telephony.enabled']])('opens %s alone when only it is bought', (app, key) => {
    const open = features([app])
    expect(open[key]).toBe(true)
    for (const other of SOLD.filter(k => k !== key)) expect(open[other], other).toBe(false)
    for (const included of INCLUDED) expect(open[included], included).toBe(true)
  })

  it('grants purchasing with the Finance application alone and keeps no purchase tier of its own', () => {
    const release = releaseOf()
    expect(features([])['purchase.enabled']).toBe(false)
    expect(features(['finance'])['purchase.enabled']).toBe(true)
    expect(release.applications.map(app => app.id)).not.toContain('purchase')
    expect(release.applications.find(app => app.id === 'finance')?.modules).toContain('liwan_purchase')
  })

  it('opens the Saudi integrations for a customer that buys nothing', () => {
    expect(features([])['integrations.enabled']).toBe(true)
  })

  it('opens customer messages alone when only messages are bought', () => {
    const open = features(['inbox'])
    expect(open['inbox.enabled']).toBe(true)
    expect(open['inbox.whatsapp']).toBe(true)
    for (const key of SOLD.filter(k => k !== 'inbox.enabled')) expect(open[key], key).toBe(false)
  })

  it('refuses to grant the always-included core, which is installed but not sold, and the free Saudi integrations, which are no application', () => {
    expect(() => compile(['core'])).toThrow(expect.objectContaining({ code: 'app_not_selectable' }))
    expect(() => compile(['integrations'])).toThrow(expect.objectContaining({ code: 'unknown_app' }))
  })
})

describe('the release declares exactly the AI keys the AI addon registers', () => {
  it('declares no AI limit the AI addon does not register', () => {
    const registered = read('platform_v5.json').tiers.find((tier: { id: string }) => tier.id === 'core').features as string[]
    const ai = registered.filter(entry => entry.split(':')[1]!.startsWith('ai.') && entry.startsWith('limit:'))
    expect(ai.map(entry => entry.split(':')[1])).toEqual(['ai.messages.monthly', 'ai.tool_calls.per_run', 'ai.tokens.monthly', 'ai.assist.monthly', 'ai.output_tokens.per_run', ...AI_ENTITLEMENT_KEYS])
    expect(registered).not.toContain('limit:ai.setup.monthly')
  })

  it('declares exactly the AI keys the AI addon registers, and the delivered ones are registered closed', () => {
    const registry = readFileSync(new URL('../../../../odoo-addons/liwan_ai/models/feature_registry.py', import.meta.url), 'utf8')
    const registeredKeys = [...registry.matchAll(/'key': '(ai\.[a-z_.]+)'/g)].map(m => m[1])
    const core = read('platform_v5.json').tiers.find((tier: { id: string }) => tier.id === 'core').features as string[]
    const declared = core.map(entry => entry.split(':')[1]!).filter(key => key.startsWith('ai.'))
    expect([...declared].sort()).toEqual([...registeredKeys].sort())
    for (const key of AI_ENTITLEMENT_KEYS) expect(core, key).toContain(`limit:${key}:0`)
  })
})
