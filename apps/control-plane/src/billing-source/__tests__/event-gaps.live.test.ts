import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { url } from '../../__tests__/commercial-helpers.js'
import { migrate } from '../../db.js'
import { findEventGaps } from '../event-gaps.js'

const suite = url ? describe : describe.skip
const NOW = new Date('2026-12-22T12:00:00Z')
const hoursAgo = (hours: number) => new Date(NOW.getTime() - hours * 3_600_000)

suite('event gap alarm', () => {
  const pool = new Pool({ connectionString: url })
  const store = (sequence: number | null, receivedAt: Date) => pool.query("INSERT INTO received_events(id,type,status,received_at,sequence) VALUES($1,'subscription.updated','handled',$2,$3)", [randomUUID(), receivedAt, sequence])

  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await pool.query('TRUNCATE received_events') })
  afterAll(async () => { await pool.end() })

  it('reports the missing range between two stored sequences once the later one is older than 25 hours', async () => {
    await store(205, hoursAgo(27))
    await store(208, hoursAgo(26))
    expect(await findEventGaps(pool, NOW)).toEqual([{ from: '206', to: '207' }])
  })

  it('waits while the later sequence is younger than 25 hours, since the sender still retries', async () => {
    await store(205, hoursAgo(27))
    await store(208, hoursAgo(24))
    expect(await findEventGaps(pool, NOW)).toEqual([])
  })

  it('reports nothing for contiguous sequences, a redelivery of one, an envelope that did not parse or a single row', async () => {
    await store(10, hoursAgo(30))
    await store(11, hoursAgo(30))
    await store(11, hoursAgo(29))
    await store(null, hoursAgo(40))
    await store(12, hoursAgo(30))
    expect(await findEventGaps(pool, NOW)).toEqual([])
    await pool.query('TRUNCATE received_events')
    await store(5, hoursAgo(30))
    expect(await findEventGaps(pool, NOW)).toEqual([])
  })

  it('does not report a gap an event that arrived late has filled, and reports each gap on its own range', async () => {
    for (const [sequence, hours] of [[1, 60], [2, 59], [4, 58], [5, 30], [9, 29], [10, 5]] as const) await store(sequence, hoursAgo(hours))
    expect(await findEventGaps(pool, NOW)).toEqual([{ from: '3', to: '3' }, { from: '6', to: '8' }])
    await store(3, hoursAgo(1))
    expect(await findEventGaps(pool, NOW)).toEqual([{ from: '6', to: '8' }])
  })
})
