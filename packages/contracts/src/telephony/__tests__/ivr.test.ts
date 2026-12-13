import { describe, expect, it } from 'vitest'
import { TelephonyIvrConfigSchema, TelephonyIvrFallbackSchema, TelephonyIvrSchema, TelephonyPromptUploadSchema } from '../ivr'
const menu = { key: 'sales', name: 'Sales', promptId: 1, timeoutSeconds: 5, attempts: 2, options: [{ digit: '1', destination: { type: 'queue', queueId: 1 } }], fallback: { type: 'hangup' } }
describe('visual IVR contracts', () => {
  it('accepts an empty, inactive configuration', () => {
    const config = { menus: [], bindings: [], closedPromptId: null }
    expect(TelephonyIvrSchema.parse({ revision: 0, draft: config, active: config, pending: false }).revision).toBe(0)
  })
  it('rejects duplicate keys, digits and missing menu bindings', () => {
    expect(TelephonyIvrConfigSchema.safeParse({ menus: [menu, menu], bindings: [], closedPromptId: null }).success).toBe(false)
    expect(TelephonyIvrConfigSchema.safeParse({ menus: [{ ...menu, options: [menu.options[0], menu.options[0]] }], bindings: [], closedPromptId: null }).success).toBe(false)
    expect(TelephonyIvrConfigSchema.safeParse({ menus: [], bindings: [{ lineId: 1, number: '+966111111111', menuKey: 'missing' }], closedPromptId: null }).success).toBe(false)
  })
  it('requires internal destinations, bounded attempts and trimmed prompt names', () => {
    expect(TelephonyIvrConfigSchema.safeParse({ menus: [{ ...menu, attempts: 4 }], bindings: [], closedPromptId: null }).success).toBe(false)
    expect(TelephonyPromptUploadSchema.parse({ name: '  Welcome  ', filename: 'welcome.wav', contentBase64: 'AA==' }).name).toBe('Welcome')
  })
})

const nestedMenus = (count: number) => Array.from({ length: count }, (_, index) => ({
  ...menu, key: `level${index}`, options: [{ digit: '1', destination: index < count - 1
    ? { type: 'menu', menuKey: `level${index + 1}` } : { type: 'extension', extensionId: 1 } }],
}))
const graph = (menus: unknown[]) => ({ menus, bindings: [], closedPromptId: null })
describe('nested IVR graph', () => {
  it('accepts five levels with forward menu references and a one-option inner menu', () => {
    expect(TelephonyIvrConfigSchema.safeParse(graph(nestedMenus(5))).success).toBe(true)
  })
  it('keeps fallback terminal and menu destinations strict', () => {
    expect(TelephonyIvrFallbackSchema.safeParse({ type: 'menu', menuKey: 'sales' }).success).toBe(false)
    const menus = nestedMenus(2)
    menus[0]!.options[0]!.destination = { type: 'menu', menuKey: 'missing' }
    expect(TelephonyIvrConfigSchema.safeParse(graph(menus)).success).toBe(false)
  })
  it('rejects self loops, indirect cycles, and six levels even without bindings', () => {
    for (const count of [1, 3]) {
      const menus = nestedMenus(count)
      menus[count - 1]!.options[0]!.destination = { type: 'menu', menuKey: 'level0' }
      expect(TelephonyIvrConfigSchema.safeParse(graph(menus)).success).toBe(false)
    }
    expect(TelephonyIvrConfigSchema.safeParse(graph(nestedMenus(6))).success).toBe(false)
  })
  it('permits DAG sharing but checks the longest path regardless of menu order', () => {
    const menus = nestedMenus(5)
    const short = { ...menu, key: 'short', options: [{ digit: '1', destination: { type: 'menu', menuKey: 'level4' } }] }
    expect(TelephonyIvrConfigSchema.safeParse(graph([short, ...menus].reverse())).success).toBe(true)
    const extra = { ...menu, key: 'extra', options: [{ digit: '1', destination: { type: 'menu', menuKey: 'level0' } }] }
    expect(TelephonyIvrConfigSchema.safeParse(graph([short, ...menus].reverse().concat([extra]))).success).toBe(false)
  })
})
