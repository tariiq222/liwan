import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { AUDIT_ACTIONS, AUDIT_OPERATION_STATUSES, AUDIT_OPERATION_TYPES, auditSubjectKindSchema } from '@liwan/commercial-contracts'
import { platformAuditResultSchema } from '@liwan/commercial-contracts/platform'
import { AUDIT_CATEGORIES, CALL_RESULT_TONE, auditActionLabel, auditActorLabel, auditFilterCount, auditFilters, auditSubject, callUserId, customerAuditTo } from '../app/components/platform-center/audit/auditView'

const read = (code: string, name: string) => JSON.parse(readFileSync(join(__dirname, '..', 'i18n', 'locales', code, `${name}.json`), 'utf8')) as Record<string, unknown>
function translator(code: string) {
  const messages = { ...read(code, 'platformCenterAudit'), ...read(code, 'platformCenterOperations') }
  const find = (key: string) => key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages)
  return { t: (key: string) => find(key) as string, te: (key: string) => typeof find(key) === 'string' }
}
const UUID = '11111111-2222-4333-8444-555555555555'
const ref = (kind: 'tenant' | 'shared_job' | 'customer', extra: Partial<{ name: string; tenant_id: string }> = {}) =>
  ({ kind, name: null, customer_id: null, tenant_id: null, invoice_id: null, ...extra })

describe('audit filters', () => {
  it('reads the URL filters and ignores what the route would refuse', () => {
    const filters = auditFilters({ action: 'order.accepted', actor: ['Sara'], customer_id: 'nope', from: '2026-12-02', to: '2026-12-01', q: 'x' })
    expect(filters).toEqual({ action: 'order.accepted', actor: 'Sara', from: '2026-12-02' })
    expect(auditFilterCount(filters)).toBe(3)
  })

  it('takes a user number for the call log and nothing else', () => {
    expect(callUserId('7')).toBe(7)
    for (const value of ['0', '-1', '1.5', 'abc', '', undefined]) expect(callUserId(value), String(value)).toBeUndefined()
  })
})

describe('audit words', () => {
  it.each(['ar', 'en'])('has words in %s for every action, operation event, category, kind and call result', (code) => {
    const { t, te } = translator(code)
    const operations = AUDIT_OPERATION_TYPES.flatMap(type => AUDIT_OPERATION_STATUSES.map(status => `operation.${type}.${status}`))
    for (const action of [...AUDIT_ACTIONS, ...operations, ...AUDIT_CATEGORIES]) {
      const label = auditActionLabel(action, t, te)
      expect(label, action).not.toBe(action)
      expect(label, action).not.toContain('undefined')
    }
    for (const kind of auditSubjectKindSchema.options) expect(te(`platformCenterAudit.kinds.${kind}`), kind).toBe(true)
    for (const result of platformAuditResultSchema.options) {
      expect(te(`platformCenterAudit.calls.results.${result}`), result).toBe(true)
      expect(CALL_RESULT_TONE[result]).toBeTruthy()
    }
  })

  it('shows an unknown action code as it is', () => {
    const { t, te } = translator('en')
    expect(auditActionLabel('something.new', t, te)).toBe('something.new')
    expect(auditActionLabel('tenant.operations', t, te)).toBe('tenant.operations')
  })

  it('names the actor, a system actor and a former account, and says nothing when there is none', () => {
    const { t } = translator('en')
    expect(auditActorLabel({ actor: 'account:1', actor_name: 'Sara' }, t)).toBe('Sara')
    expect(auditActorLabel({ actor: 'system', actor_name: null }, t)).toBe('System')
    expect(auditActorLabel({ actor: 'legacy-uid:9', actor_name: null }, t)).toBe('Former account 9')
    expect(auditActorLabel({ actor: 'platform:3', actor_name: null }, t)).toBe('platform:3')
    expect(auditActorLabel({ actor: null, actor_name: null }, t)).toBeNull()
  })
})

describe('audit subjects', () => {
  it('opens a workspace and a shared job in the centre, for a viewer who may', () => {
    const workspace = { subject: UUID, subject_ref: ref('tenant', { name: 'Acme', tenant_id: UUID }) }
    expect(auditSubject(workspace, true)).toEqual({ name: 'Acme', to: { path: `/platform-center/workspaces/${UUID}` } })
    expect(auditSubject(workspace, false).to).toBeNull()
    expect(auditSubject({ subject: UUID, subject_ref: ref('shared_job') }, true)).toEqual({ name: UUID, to: { path: `/platform-center/operations/${UUID}`, query: { source: 'shared' } } })
  })

  it('has no page for a customer and no name for a withheld subject', () => {
    expect(auditSubject({ subject: null, subject_ref: ref('customer') }, true)).toEqual({ name: null, to: null })
  })
})

describe('the workspace record\'s link to the log', () => {
  it('filters the log to the owning customer, only for a reader of the log and only when there is a customer', () => {
    const customer = '88888888-2222-4333-8444-555555555555'
    expect(customerAuditTo(customer, true)).toEqual({ path: '/platform-center/audit', query: { customer_id: customer } })
    expect(customerAuditTo(customer, false)).toBeNull()
    expect(customerAuditTo(null, true)).toBeNull()
  })
})
