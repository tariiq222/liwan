import { expect, it } from 'vitest'
import { isInboxRecordQuery } from '../inboxEventQueries'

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
  ['order list', ['inbox', 'orders', { state: 'ordered' }]],
  ['flow list', ['inbox', 'flows', 'channel', 5, {}]],
  ['template list', ['inbox', 'templates', 5]],
  ['campaign', ['inbox', 'campaigns', 'detail', 10]],
  ['report', ['inbox', 'reports', 'template', 2, {}]],
  ['unknown resource', ['inbox', 'future-dynamic', 1]],
])('reads the %s as a collection', (_name, key) => {
  expect(isInboxRecordQuery(key)).toBe(false)
})
