import { afterEach, describe, expect, it, vi } from 'vitest'
import { createInboxDrafts, emptyInboxDraft } from '../../composables/inbox/inboxDrafts'
import { createChatDrafts } from '../chatDrafts'
import { clearSessionDrafts } from '../sessionDrafts'

function memoryStorage() {
  const map = new Map<string, string>()
  return {
    map,
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => { map.set(key, value) },
    removeItem: (key: string) => { map.delete(key) },
    key: (index: number) => [...map.keys()][index] ?? null,
    get length() { return map.size },
  }
}

afterEach(() => vi.unstubAllGlobals())

describe('clearSessionDrafts', () => {
  it('removes chat, inbox and assistant drafts and nothing else', () => {
    const store = memoryStorage()
    vi.stubGlobal('sessionStorage', store)
    createChatDrafts(() => store).set(1, 10, 'a')
    createInboxDrafts(() => store).set(2, 11, { ...emptyInboxDraft(), note: 'internal' })
    store.setItem('liwan:ai-draft:run:call', '{}')
    store.setItem('liwan-nav:1', 'keep')
    clearSessionDrafts()
    expect([...store.map.keys()]).toEqual(['liwan-nav:1'])
  })

  it('does not throw when storage is blocked', () => {
    vi.stubGlobal('sessionStorage', { get length(): number { throw new Error('blocked') } })
    expect(() => clearSessionDrafts()).not.toThrow()
  })
})
