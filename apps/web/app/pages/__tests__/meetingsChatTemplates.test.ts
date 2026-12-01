import { existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// The chat route structure. The page template guards live in PAGE_TEMPLATES in tools/ui_policy.py; the
// behaviour is pinned by e2e/tasmim6-6c-*.spec.ts.
const app = resolve(import.meta.dirname, '../..')

describe('chat stays on the conversation frame', () => {
  it('the thread and the info panel are one page; the old two pages are gone', () => {
    expect(existsSync(resolve(app, 'pages/chat/[id]/[[panel]].vue'))).toBe(true)
    expect(existsSync(resolve(app, 'pages/chat/[id]/index.vue'))).toBe(false)
    expect(existsSync(resolve(app, 'pages/chat/[id]/info.vue'))).toBe(false)
  })
})
