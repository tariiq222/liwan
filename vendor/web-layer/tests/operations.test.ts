import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { platformOperationDetailSchema, platformOperationSchema } from '@liwan/commercial-contracts/platform/read'
import { describe, expect, it } from 'vitest'
import {
  OPERATION_STATUS_FILTERS, operationBackTo, operationFilters, operationNeedsAttention, operationStatusTone, operationTime, operationTo,
} from '../app/components/platform-center/operations/operationView'

const ID = '11111111-2222-4333-8444-555555555555'
const AT = '2026-12-01T08:00:00.000Z'
const LATER = '2026-12-02T08:00:00.000Z'
const locale = (code: string) => JSON.parse(readFileSync(join(__dirname, '..', 'i18n', 'locales', code, 'platformCenterOperations.json'), 'utf8')).platformCenterOperations

describe('the operations list filters', () => {
  it('reads a workspace id and any status the control plane accepts from the URL', () => {
    expect(operationFilters({ workspace_id: ID, status: 'needs_intervention' })).toEqual({ workspaceId: ID, status: 'needs_intervention' })
  })

  it('reads anything it would refuse as no filter', () => {
    expect(operationFilters({ workspace_id: 'nope', status: 'deleted' })).toEqual({ workspaceId: '', status: 'all' })
    expect(operationFilters({ status: ['failed', 'queued'] })).toEqual({ workspaceId: '', status: 'all' })
    expect(operationFilters({})).toEqual({ workspaceId: '', status: 'all' })
  })
})

describe('an operation row', () => {
  it('shows a shared job\'s last event, a legacy operation\'s update, else the creation time', () => {
    const times = { created_at: AT, updated_at: LATER, last_event_at: LATER }
    expect(operationTime({ ...times, source: 'shared' })).toEqual({ kind: 'lastEvent', at: LATER })
    expect(operationTime({ ...times, source: 'shared', last_event_at: null })).toEqual({ kind: 'created', at: AT })
    expect(operationTime({ ...times, source: 'legacy' })).toEqual({ kind: 'updated', at: LATER })
    expect(operationTime({ ...times, source: 'legacy', updated_at: null })).toEqual({ kind: 'created', at: AT })
  })

  it('opens the record with its source and comes back only to the list or a workspace page', () => {
    expect(operationTo({ id: ID, source: 'shared' }, '/platform-center/operations?status=failed')).toEqual({
      path: `/platform-center/operations/${ID}`, query: { source: 'shared', returnTo: '/platform-center/operations?status=failed' },
    })
    expect(operationBackTo('/platform-center/operations?status=failed&page=2')).toBe('/platform-center/operations?status=failed&page=2')
    expect(operationBackTo(`/platform-center/workspaces/${ID}`)).toBe(`/platform-center/workspaces/${ID}`)
    expect(operationBackTo('https://example.com/platform-center/operations')).toBe('/platform-center/operations')
    expect(operationBackTo('/settings')).toBe('/platform-center/operations')
  })

  it('flags an operation that stopped for an operator or left its deployment unfinished', () => {
    const done = { status: 'succeeded', stage: 'verified', deployment_incomplete: false } as const
    expect(operationNeedsAttention(done)).toBe(false)
    expect(operationNeedsAttention({ ...done, status: 'needs_intervention' })).toBe(true)
    expect(operationNeedsAttention({ ...done, deployment_incomplete: true })).toBe(true)
    expect(operationNeedsAttention({ ...done, stage: 'deployment_incomplete' })).toBe(true)
  })
})

describe('the operations wording', () => {
  const statuses = platformOperationSchema.shape.status.options
  const shape = platformOperationDetailSchema.shape

  it.each(['ar', 'en'])('%s words every status, filter and state the read model can answer', (code) => {
    const words = locale(code)
    for (const value of [...statuses, ...OPERATION_STATUS_FILTERS]) expect(words.status, value).toHaveProperty([value])
    for (const value of shape.publication.unwrap().shape.status.options) expect(words.publication.states, value).toHaveProperty([value])
    for (const value of shape.recovery.unwrap().shape.state.options) expect(words.recovery.states, value).toHaveProperty([value])
    for (const value of shape.abandonment.unwrap().shape.state.options) expect(words.abandonment.states, value).toHaveProperty([value])
    for (const value of shape.retry.shape.reason.unwrap().options) expect(words.retry, value).toHaveProperty([value])
  })

  it('gives every status a tone and an unknown one a neutral tone', () => {
    for (const value of statuses.filter(status => status !== 'queued')) expect(operationStatusTone(value), value).not.toBe('neutral')
    expect(operationStatusTone('toString')).toBe('neutral')
  })
})
