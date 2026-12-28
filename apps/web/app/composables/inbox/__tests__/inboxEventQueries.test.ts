import { describe, expect, it } from 'vitest'
import { inboxEventAffectsQuery, isInboxRecordQuery } from '../inboxEventQueries'

const owner = { companyId: 1, userId: 2 }

it.each([
  ['conversation', ['inbox', 'conversation', 3]],
  ['message history', ['inbox', 'messages', 3]],
  ['newest messages', ['inbox', 'messages', 3, 'latest']],
  ['template', ['inbox', 'template', 2]],
  ['order', ['inbox', 'order', 80]],
  ['orders of a conversation', ['inbox', 'orders', 'conversation', 3]],
  ['submissions of a conversation', ['inbox', 'flows', 'conversation', 3]],
])('reads the %s as a record', (_name, key) => {
  expect(isInboxRecordQuery(key)).toBe(true)
})

it.each([
  ['conversation list', ['inbox', 'conversations', {}]],
  ['conversation counts', ['inbox', 'conversations', 'counts', { priority: 'high' }, owner]],
  ['linked opportunity', ['inbox', 'conversation-opportunity', 3]],
  ['order list', ['inbox', 'orders', { state: 'ordered' }]],
  ['flow list', ['inbox', 'flows', 'channel', 5, {}]],
  ['template list', ['inbox', 'templates', 5]],
  ['campaign', ['inbox', 'campaigns', 'detail', 10]],
  ['report', ['inbox', 'reports', 'template', 2, {}]],
  ['unknown resource', ['inbox', 'future-dynamic', 1]],
])('reads the %s as a collection', (_name, key) => {
  expect(isInboxRecordQuery(key)).toBe(false)
})

describe('inboxEventAffectsQuery', () => {
  const conv3 = new Set([3])
  const conv4 = new Set([4])
  const tpl2 = new Set([2])
  const none = new Set<number>()

  it('ignores conversation and template events for the campaigns sidebar count while keeping campaign lists affected', () => {
    for (const key of [['inbox', 'campaigns', 'sidebar'], ['inbox', 'campaigns', 'sidebar', owner]]) {
      expect(inboxEventAffectsQuery(key, undefined, conv3, none)).toBe(false)
      expect(inboxEventAffectsQuery(key, undefined, none, tpl2)).toBe(false)
      expect(inboxEventAffectsQuery(key, undefined, conv3, tpl2)).toBe(false)
    }
    const listKey = ['inbox', 'campaigns', 'list', {}]
    expect(inboxEventAffectsQuery(listKey, undefined, conv3, none)).toBe(true)
    expect(inboxEventAffectsQuery(listKey, undefined, none, tpl2)).toBe(true)
  })

  it('ignores conversation and template events for the report filter names while keeping the reports themselves affected', () => {
    for (const by of ['channel', 'department', 'agent']) {
      expect(inboxEventAffectsQuery(['inbox', 'reports', 'options', by, null], undefined, conv3, tpl2)).toBe(false)
    }
    expect(inboxEventAffectsQuery(['inbox', 'reports', 'overview', {}], undefined, conv3, none)).toBe(true)
  })

  it('matches a linked-opportunity query only when the event names its own conversation', () => {
    const key = ['inbox', 'conversation-opportunity', 3]
    expect(inboxEventAffectsQuery(key, undefined, conv3, none)).toBe(true)
    expect(inboxEventAffectsQuery(key, undefined, conv4, none)).toBe(false)
    expect(inboxEventAffectsQuery(key, undefined, none, tpl2)).toBe(false)
  })

  it('marks the conversation counts query affected by conversation events only', () => {
    const key = ['inbox', 'conversations', 'counts', { priority: 'high' }, owner]
    expect(inboxEventAffectsQuery(key, undefined, conv3, none)).toBe(true)
    expect(inboxEventAffectsQuery(key, undefined, none, tpl2)).toBe(false)
  })
})
