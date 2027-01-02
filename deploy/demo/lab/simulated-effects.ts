import { randomBytes } from 'node:crypto'
import { readFile, rm, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import type { DemoEffects } from '../../../apps/control-plane/src/demo/effect-runner.js'

/** Synthetic host effects only: files beneath the private temporary directory, never Odoo, Docker or a remote service. */
export function simulatedEffects(stateDir: string): { effects: DemoEffects; counts: Record<'clone' | 'rotate' | 'extend' | 'drop', number> } {
  const counts = { clone: 0, rotate: 0, extend: 0, drop: 0 }
  const path = (database: string) => {
    if (!/^liwan_demo_[a-f0-9]{12}$/.test(database)) throw new Error('lab_effect_database_refused')
    return join(stateDir, 'classifications', `${database}.json`)
  }
  const existing = async (database: string): Promise<{ expiresAt: string; login: string }> => JSON.parse(await readFile(path(database), 'utf8'))
  const credentials = (login: string) => ({ login, password: randomBytes(24).toString('hex'), deviceToken: randomBytes(24).toString('hex') })
  return { counts, effects: {
    async clone(input) {
      if (!/^demo-[a-f0-9]{12}\.demo\.example\.test$/.test(input.host) || !input.login.endsWith('@company.example.test')) throw new Error('lab_effect_identity_refused')
      await writeFile(path(input.database), JSON.stringify({ expiresAt: input.expiresAt, login: input.login }), { flag: 'wx', mode: 0o600 })
      counts.clone++
      return credentials(input.login)
    },
    async rotate(database) { const row = await existing(database); counts.rotate++; return credentials(row.login) },
    async extend(database, expiresAt) { const row = await existing(database); await writeFile(path(database), JSON.stringify({ ...row, expiresAt })); counts.extend++ },
    async drop(database) { await rm(path(database), { force: true }); counts.drop++ },
  } }
}
