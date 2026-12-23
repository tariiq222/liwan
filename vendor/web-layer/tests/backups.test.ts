import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { platformBackupStatusSchema } from '@liwan/commercial-contracts/platform/read'
import { describe, expect, it } from 'vitest'
import { backupRows, scheduledTone, snapshotAgeMinutes } from '../app/components/platform-center/backups/backupView'

const ID = '11111111-2222-4333-8444-555555555555'
const AT = '2026-12-01T08:00:00.000Z'
const scheduled = {
  state: 'reported', reported_at: AT, captured_at: AT, outcome: 'captured', daily: 'ok', prune: 'ok', storage: 'offsite', rpo_breached: false,
} as const
const evidence = { scheduled, drill: null, watch: null }
const status = platformBackupStatusSchema.parse({
  checked_at: AT, control: evidence, total: 1, page: 1, page_size: 25,
  items: [{ workspace_id: ID, workspace_name: 'Workspace', customer_id: null, ...evidence, manual: null }],
})

describe('the backup evidence rows', () => {
  it('puts the control plane first, without a link or manual backups, then links each workspace to its page', () => {
    const [control, workspace] = backupRows(status, 'Control', true)
    expect(control).toMatchObject({ id: 'control-plane', label: 'Control', scheduled })
    expect(control!.to).toBeUndefined()
    expect(control!.manual).toBeUndefined()
    expect(workspace).toMatchObject({ id: ID, label: 'Workspace', to: { path: `/platform-center/workspaces/${ID}` }, manual: null })
  })

  it('has only the workspaces when the control plane reports nothing about itself', () => {
    expect(backupRows({ ...status, control: null }, 'Control', true).map(row => row.id)).toEqual([ID])
  })

  it('names a workspace without linking it for a viewer who may not open workspaces', () => {
    const [, workspace] = backupRows(status, 'Control', false)
    expect(workspace).toMatchObject({ id: ID, label: 'Workspace' })
    expect(workspace!.to).toBeUndefined()
  })

  it('tones the scheduled backup by its worst fact', () => {
    expect(scheduledTone(scheduled)).toBe('info')
    expect(scheduledTone({ ...scheduled, state: 'uncovered' })).toBe('neutral')
    expect(scheduledTone({ ...scheduled, outcome: 'failed' })).toBe('destructive')
    for (const fact of [{ outcome: 'held' }, { daily: 'owed' }, { daily: 'failed' }, { prune: 'failed' }, { rpo_breached: true }] as const) {
      expect(scheduledTone({ ...scheduled, ...fact }), JSON.stringify(fact)).toBe('warning')
    }
  })

  it('ages a snapshot in whole minutes at the time of the reading', () => {
    expect(snapshotAgeMinutes('2026-12-01T07:00:20.000Z', AT)).toBe(60)
    expect(snapshotAgeMinutes(null, AT)).toBeNull()
  })
})

describe('the pages\' wording', () => {
  const root = join(__dirname, '..')
  const files = [
    'app/pages/platform-center/operations/index.vue', 'app/pages/platform-center/operations/[id].vue',
    'app/pages/platform-center/backups/index.vue', 'app/components/platform-center/backups/BackupEvidence.vue',
  ]
  const lookup = (code: string, key: string) => {
    const [file] = key.split('.') as [string]
    const messages = JSON.parse(readFileSync(join(root, 'i18n', 'locales', code, `${file}.json`), 'utf8')) as unknown
    return key.split('.').reduce<unknown>((value, part) => (value as Record<string, unknown> | undefined)?.[part], messages)
  }

  it.each(files)('%s names only keys that both languages have', (file) => {
    const keys = [...readFileSync(join(root, file), 'utf8').matchAll(/'(platformCenter[A-Za-z]*(?:\.[A-Za-z_]+)+)'/g)].map(match => match[1]!)
    expect(keys.length).toBeGreaterThan(0)
    for (const code of ['ar', 'en']) for (const key of keys) expect(lookup(code, key), `${code} ${key}`).toBeTypeOf('string')
  })
})
