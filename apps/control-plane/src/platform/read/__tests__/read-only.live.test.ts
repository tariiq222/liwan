import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { CommercialHttpError } from '../../../commercial/lifecycle.js'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { READ_ROUTES } from '../index.js'
import { probeReadOnly } from './read-only-pool.js'
import { inputOf, pathOf } from './route-samples.js'

// Every route of `READ_ROUTES` runs its own handler on a pool that refuses anything but a plain read. A 200, a 404 (the sample id is unknown)
// and a 409 (the workspace backups outside shared mode) all prove the same thing: the guard saw no write.
describe.skipIf(!url)('platform read: every route runs on a read-only pool (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })
  afterEach(() => { vi.unstubAllEnvs() })

  for (const mode of ['shared', 'dedicated']) {
    for (const route of READ_ROUTES) {
      it(`${route.name} (tenancy ${mode}) runs no statement that is not a plain read`, async () => {
        vi.stubEnv('LIWAN_TENANCY_MODE', mode)
        const probe = await probeReadOnly(route, pool, pathOf(route), inputOf(route))
        expect(probe.violations).toEqual([])
        if ('error' in probe) expect(probe.error, route.name).toBeInstanceOf(CommercialHttpError)
        else expect([200, 404, 409]).toContain(probe.answer.status)
      })
    }
  }
})
