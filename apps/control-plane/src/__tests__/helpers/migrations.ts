import type { Pool } from 'pg'
import { loadMigrations, transaction } from '../../db.js'

/** Brings an empty database to the last version before `version` and records each one, as the release before that migration left it. */
export async function migrateBelow(pool: Pool, version: number): Promise<void> {
  await transaction(pool, async client => {
    await client.query('CREATE TABLE schema_migrations(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())')
    for (const [applied, body] of await loadMigrations()) {
      if (applied >= version) continue
      // An empty database has no payment token to seal; the data-step migrations only check that the step is open.
      await client.query("SET LOCAL liwan.seal_payment_tokens = 'on'")
      await client.query(body)
      await client.query("SET LOCAL liwan.seal_payment_tokens = 'off'")
      await client.query('INSERT INTO schema_migrations(version) VALUES($1)', [applied])
    }
  })
}
