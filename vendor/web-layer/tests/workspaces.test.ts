import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { commercialModeSchema, sharedJobStateSchema, tenantDeletionRequestSchema } from '@liwan/commercial-contracts'
import {
  PLATFORM_WORKSPACE_OPERATION_TYPES, platformDemoSchema, platformOperationSchema, platformWorkspaceStatusSchema,
} from '@liwan/commercial-contracts/platform/read'
import {
  DEMO_STATE_TONES, HOSTING_MODELS, RESTORE_STATE_TONES, WORKSPACE_STATUS_TONES,
  isReinstating, policyRows, validWithdrawReason, withdrawErrorKey, workspaceMode, workspacePath,
} from '../app/components/platform-center/workspaces/workspaces'

const messages = (locale: 'ar' | 'en', family = 'platformCenterWorkspaces') => JSON.parse(readFileSync(join(__dirname, `../i18n/locales/${locale}/${family}.json`), 'utf8'))[family]
const at = (tree: unknown, key: string) => key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], tree)

describe('workspace list and record addresses', () => {
  it('takes only a commercial mode from the address', () => {
    expect(workspaceMode('saas')).toBe('saas')
    expect(workspaceMode('non_saas')).toBe('non_saas')
    for (const value of ['__all__', '', 'SAAS', ['saas'], undefined]) expect(workspaceMode(value)).toBeUndefined()
  })

  it('builds the record link', () => {
    expect(workspacePath('a b')).toBe('/platform-center/workspaces/a%20b')
  })
})

describe('policyRows', () => {
  it('puts desired and observed side by side, sorted, and marks what differs', () => {
    expect(policyRows({ 'users.limit': 5, 'crm.enabled': true }, { 'users.limit': 5, 'crm.enabled': false, 'storage.limit_mb': null })).toEqual([
      { key: 'crm.enabled', desired: true, observed: false, differs: true },
      { key: 'storage.limit_mb', desired: undefined, observed: null, differs: true },
      { key: 'users.limit', desired: 5, observed: 5, differs: false },
    ])
  })

  it('marks nothing when one side reported no policy', () => {
    expect(policyRows({ 'crm.enabled': true }, null)).toEqual([{ key: 'crm.enabled', desired: true, observed: undefined, differs: false }])
    expect(policyRows(null, null)).toEqual([])
  })
})

describe('withdrawal', () => {
  it('accepts a reason of 3 to 1000 characters after trimming', () => {
    expect(validWithdrawReason('abc')).toBe(true)
    expect(validWithdrawReason('a'.repeat(1000))).toBe(true)
    for (const reason of ['', 'ab', '  ab  ', 'a'.repeat(1001)]) expect(validWithdrawReason(reason)).toBe(false)
  })

  it('words the point of no return on its own and the rest as the centre does', () => {
    const refusal = (code: string) => ({ data: { data: { code } } })
    expect(withdrawErrorKey(refusal('deletion_in_progress'))).toBe('platformCenterWorkspaces.withdraw.errors.deletion_in_progress')
    expect(withdrawErrorKey(refusal('not_found'))).toBe('platformCenter.errors.not_found')
    expect(withdrawErrorKey(refusal('rate_limited'))).toBe('platformCenter.errors.rate_limited')
    expect(withdrawErrorKey(new Error('x'))).toBe('platformCenter.errors.generic')
  })

  it('says access is being restored only for a withdrawn request whose access had stopped', () => {
    const request = (state: string, deleting_at: string | null) => ({ state, deleting_at }) as Parameters<typeof isReinstating>[0]
    expect(isReinstating(request('withdrawn', '2026-12-01T00:00:00Z'))).toBe(true)
    expect(isReinstating(request('withdrawn', null))).toBe(false)
    expect(isReinstating(request('deleting', '2026-12-01T00:00:00Z'))).toBe(false)
  })
})

describe('workspace words', () => {
  const groups: Record<string, readonly string[]> = {
    'status': platformWorkspaceStatusSchema.options,
    'mode': commercialModeSchema.options,
    'hosting': HOSTING_MODELS,
    'demos.state': platformDemoSchema.shape.state.options,
    'backups.restoreState': sharedJobStateSchema.options,
    'backups.refusal': ['operations_unavailable', 'job_in_progress'],
    'withdraw.states': tenantDeletionRequestSchema.shape.state.options,
    'withdraw.withdrawnBy': tenantDeletionRequestSchema.shape.withdrawn_by.unwrap().options,
    'withdraw.renewal': tenantDeletionRequestSchema.shape.renewal_outcome.unwrap().options,
    'withdraw.errors': ['deletion_in_progress'],
  }

  it.each(['ar', 'en'] as const)('has a %s word for every value the control plane can answer', (locale) => {
    const tree = messages(locale)
    for (const [group, values] of Object.entries(groups)) {
      for (const value of values) expect(at(tree, `${group}.${value}`), `${locale}: ${group}.${value}`).toEqual(expect.any(String))
    }
  })

  // Operation types and statuses are worded once, by the operations pages.
  it.each(['ar', 'en'] as const)('finds a %s word for the operations the record lists', (locale) => {
    const tree = messages(locale, 'platformCenterOperations')
    for (const type of PLATFORM_WORKSPACE_OPERATION_TYPES) expect(at(tree, `types.${type}`), type).toEqual(expect.any(String))
    for (const status of platformOperationSchema.shape.status.options) expect(at(tree, `status.${status}`), status).toEqual(expect.any(String))
  })

  it('gives every status a tone', () => {
    expect(Object.keys(WORKSPACE_STATUS_TONES)).toEqual(expect.arrayContaining([...platformWorkspaceStatusSchema.options]))
    expect(Object.keys(DEMO_STATE_TONES)).toEqual(expect.arrayContaining([...platformDemoSchema.shape.state.options]))
    expect(Object.keys(RESTORE_STATE_TONES)).toEqual(expect.arrayContaining([...sharedJobStateSchema.options]))
  })
})
