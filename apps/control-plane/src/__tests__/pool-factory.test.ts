import type { ClientBase } from 'pg'
import { expect, it, vi } from 'vitest'
import { createPool } from '../db.js'

it.each([[false, 30_000], [true, 600_000]])('applies policy after DSN startup options (migration=%s)', async (migration, statement) => {
  const url = 'postgres://runtime@127.0.0.1/example?statement_timeout=0&idle_in_transaction_session_timeout=0'
  const pool = createPool(`${url}&query_timeout=1&query%5Ftimeout=2`, { max: 5, migration })
  try {
    expect(pool.options).toMatchObject({ connectionString: url, max: 5, connectionTimeoutMillis: 5_000 })
    const query = vi.fn().mockResolvedValue(undefined)
    await pool.options.onConnect!({ query } as unknown as ClientBase)
    expect(query).toHaveBeenCalledExactlyOnceWith({ text: `SET statement_timeout = ${statement}; SET idle_in_transaction_session_timeout = 300000`, query_timeout: 5_000 })
  } finally { await pool.end() }
})
