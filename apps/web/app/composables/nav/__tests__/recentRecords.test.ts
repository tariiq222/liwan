import { afterEach, describe, expect, it, vi } from 'vitest'
import { forgetRecentRecords, RECENT_RECORDS_MAX, recentRecordsOwner, rememberRecentRecord, savedRecentRecords } from '../recentRecords'

afterEach(() => vi.unstubAllGlobals())

describe('recently opened records', () => {
  it('moves a record to the front without repeating it and keeps the newest few', () => {
    let items = [] as ReturnType<typeof rememberRecentRecord>
    for (let id = 1; id <= RECENT_RECORDS_MAX + 2; id++) items = rememberRecentRecord(items, { id, name: `P${id}` })
    expect(items.map(item => item.id)).toEqual([7, 6, 5, 4, 3])
    expect(rememberRecentRecord(items, { id: 4, name: 'Renamed' }).map(item => [item.id, item.name])).toEqual([[4, 'Renamed'], [7, 'P7'], [6, 'P6'], [5, 'P5'], [3, 'P3']])
  })

  it('cuts a long name so the cookie stays small', () => {
    expect(rememberRecentRecord([], { id: 1, name: 'ا'.repeat(100) })[0]!.name).toHaveLength(40)
  })

  it('reads only what the same person saved in the same company', () => {
    const owner = recentRecordsOwner(3, 9)
    const cookie = { owner: owner!, items: [{ id: 5, name: 'x' }, { id: -1, name: 'bad' }, { id: 6, name: 7 as unknown as string }] }
    expect(savedRecentRecords(cookie, owner)).toEqual([{ id: 5, name: 'x' }])
    expect(savedRecentRecords(cookie, recentRecordsOwner(3, 10))).toEqual([])
    expect(savedRecentRecords(cookie, null)).toEqual([])
    expect(savedRecentRecords(null, owner)).toEqual([])
  })

  it('expires recent-record cookies with SameSite=Lax and adds Secure on HTTPS', () => {
    const writes: string[] = []
    const jar = {
      get cookie() { return 'liwan-recent-project=a; session_id=keep; liwan-recent-meeting=b' },
      set cookie(value: string) { writes.push(value) },
    }
    vi.stubGlobal('location', { protocol: 'http:' })
    forgetRecentRecords(jar)
    expect(writes).toEqual([
      'liwan-recent-project=; Max-Age=0; Path=/; SameSite=Lax',
      'liwan-recent-meeting=; Max-Age=0; Path=/; SameSite=Lax',
    ])

    writes.length = 0
    vi.stubGlobal('location', { protocol: 'https:' })
    forgetRecentRecords(jar)
    expect(writes).toEqual([
      'liwan-recent-project=; Max-Age=0; Path=/; SameSite=Lax; Secure',
      'liwan-recent-meeting=; Max-Age=0; Path=/; SameSite=Lax; Secure',
    ])
  })
})
