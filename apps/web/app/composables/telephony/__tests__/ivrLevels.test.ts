import { describe, expect, it } from 'vitest'
import type { TelephonyIvrConfig, TelephonyIvrMenu } from '@liwan/contracts'
import { focusIvrGraph, ivrGraph, ivrMenuReferences, ivrStructureError, simulateIvr } from '../ivrRouting'
const leaf = (key: string): TelephonyIvrMenu => ({ key, name: key, promptId: 4, timeoutSeconds: 5, attempts: 2, options: [{ digit: '1', destination: { type: 'extension', extensionId: 9 } }], fallback: { type: 'hangup' } })
const chain = (length: number): TelephonyIvrConfig => ({ menus: Array.from({ length }, (_, index) => ({ ...leaf(`m${index}`), ...(index < length - 1 ? { options: [{ digit: '1', destination: { type: 'menu' as const, menuKey: `m${index + 1}` } }] } : {}) })), bindings: [{ lineId: 2, number: '+966111111111', menuKey: 'm0' }], closedPromptId: null })
const line = { id: 2, numbers: [{ number: '+966111111111', followBusinessHours: false, destination: null }] }
describe('multilevel IVR editor routing', () => {
  it('links every submenu in the diagram and keeps distinct menu rows when focusing', () => {
    const graph = focusIvrGraph(ivrGraph(chain(3), [line], undefined), 'did:2:+966111111111')
    expect(graph.edges).toContainEqual({ from: 'option:m0:1', to: 'menu:m1', kind: 'next' })
    expect(new Set(graph.nodes.filter(node => node.kind === 'menu').map(node => node.row)).size).toBe(3)
    expect(graph.nodes.find(node => node.id === 'menu:m2')!.column).toBeGreaterThan(graph.nodes.find(node => node.id === 'menu:m1')!.column)
  })
  it('offers a compact selected-level view with submenu destinations ready to drill into', () => {
    const graph = focusIvrGraph(ivrGraph(chain(5), [line], undefined), 'menu:m0', true)
    expect(graph.nodes.map(node => node.id)).toEqual(['menu:m0', 'option:m0:1', 'fallback:m0'])
    expect(graph.nodes.find(node => node.id === 'option:m0:1')?.destination).toEqual({ type: 'menu', menuKey: 'm1' })
    expect(Math.max(...graph.nodes.map(node => node.column))).toBe(1)
  })
  it('resets retry budget at each level and consumes digits in order', () => {
    const result = simulateIvr(chain(3), line, undefined, '+966111111111', '2026-12-14', '10:00', ['9', '1', '8', '1', '1'])
    expect(result).toMatchObject({ reason: 'digit', destination: { type: 'extension', extensionId: 9 }, attempts: 1 })
    expect(result.path).toEqual(['did:2:+966111111111', 'menu:m0', 'option:m0:1', 'menu:m1', 'option:m1:1', 'menu:m2', 'option:m2:1'])
  })
  it('consumes each retry input once even when several option digits are configured', () => {
    const config = chain(5)
    for (const menu of config.menus) menu.options.push({ digit: '2', destination: { type: 'extension', extensionId: 14 } })
    expect(simulateIvr(config, line, undefined, '+966111111111', '2026-12-14', '10:00', ['1', '9', '1', '1', '1', '2'])).toMatchObject({ reason: 'digit', destination: { type: 'extension', extensionId: 14 } })
  })
  it('uses the current submenu fallback on exhausted attempts or missing media', () => {
    expect(simulateIvr(chain(3), line, undefined, '+966111111111', '2026-12-14', '10:00', ['1', '8', '9'])).toMatchObject({ reason: 'fallback', path: ['did:2:+966111111111', 'menu:m0', 'option:m0:1', 'menu:m1', 'fallback:m1'], attempts: 2 })
    expect(simulateIvr(chain(3), line, undefined, '+966111111111', '2026-12-14', '10:00', ['1'], ['m1'])).toMatchObject({ reason: 'media', path: ['did:2:+966111111111', 'menu:m0', 'option:m0:1', 'menu:m1', 'fallback:m1'] })
  })
  it('checks all paths including unbound menus, allows sharing and rejects cycles/missing/depth', () => {
    expect(ivrStructureError(chain(5))).toBeNull()
    expect(ivrStructureError(chain(6))).toBe('depth')
    const cycle = chain(3); cycle.menus[2]!.options[0]!.destination = { type: 'menu', menuKey: 'm0' }
    expect(ivrStructureError({ ...cycle, bindings: [] })).toBe('cycle')
    const missing = chain(2); missing.menus.pop(); expect(ivrStructureError(missing)).toBe('missing')
    const shared = chain(3); shared.menus[0]!.options.push({ digit: '2', destination: { type: 'menu', menuKey: 'm2' } }); expect(ivrStructureError(shared)).toBeNull()
  })
  it('protects submenu references in active and draft snapshots', () => {
    expect(ivrMenuReferences('m1', [chain(2), chain(2)])).toEqual(['m0'])
  })
})
