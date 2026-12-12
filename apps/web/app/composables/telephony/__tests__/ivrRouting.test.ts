import { describe, expect, it } from 'vitest'
import { ivrGraph, focusIvrGraph, simulateIvr, promptReferences, validatePromptFile } from '../ivrRouting'

const config = { menus: [{ key: 'main', name: 'Main', promptId: 4, timeoutSeconds: 5, attempts: 2, options: [{ digit: '1', destination: { type: 'queue' as const, queueId: 8 } }], fallback: { type: 'hangup' as const } }], bindings: [{ lineId: 2, number: '+966111111111', menuKey: 'main' }], closedPromptId: 7 }
const line = { id: 2, numbers: [{ number: '+966111111111', followBusinessHours: true, destination: { type: 'extension' as const, extension: { id: 9, number: '1009', userName: null }, queue: null, announcement: null, number: null } }] }
const hours = { timezone: 'Asia/Riyadh', weekly: [{ day: 0, startMinute: 540, endMinute: 1020 }], exceptions: [{ date: '2026-12-14', windows: [] }], closedDestination: { type: 'hangup' as const, extension: null, queue: null, announcement: null, number: null } }
describe('visual IVR route model', () => {
  it('shows every configured branch and the direct route for an unbound number', () => {
    const graph = ivrGraph(config, [line], hours)
    expect(graph.nodes.map(node => node.id)).toEqual(expect.arrayContaining(['did:2:+966111111111', 'hours:2:+966111111111', 'closed:2:+966111111111', 'menu:main', 'option:main:1', 'fallback:main']))
    expect(graph.edges.map(edge => edge.kind)).toEqual(expect.arrayContaining(['open', 'closed', 'digit', 'fallback']))
    expect(ivrGraph({ ...config, bindings: [] }, [line], hours).nodes.some(node => node.kind === 'direct')).toBe(true)
  })
  it('focuses one number with every reachable branch and retains an explicit whole-map view', () => {
    const graph = ivrGraph(config, [line, { ...line, id: 3 }], hours)
    const focused = focusIvrGraph(graph, 'did:2:+966111111111')
    expect(focused.nodes.map(node => node.id)).toEqual(expect.arrayContaining(['hours:2:+966111111111', 'closed:2:+966111111111', 'menu:main', 'option:main:1', 'fallback:main']))
    expect(focused.nodes.some(node => node.id === 'did:3:+966111111111')).toBe(false)
    expect(focused.nodes.find(node => node.id === 'menu:main')?.row).toBe(0)
    expect(focusIvrGraph(graph, ':all').nodes.length).toBe(graph.nodes.length)
  })
  it('uses date overrides before weekly hours and includes the closed prompt', () => {
    expect(simulateIvr(config, line, hours, '+966111111111', '2026-12-14', '10:00', ['1'])).toMatchObject({ reason: 'exception', destination: { type: 'hangup' }, promptId: 7 })
  })
  it('honours inclusive opening and exclusive closing in company local time', () => {
    expect(simulateIvr(config, line, hours, '+966111111111', '2026-12-14', '09:00', ['1']).reason).toBe('exception')
    expect(simulateIvr(config, line, { ...hours, exceptions: [] }, '+966111111111', '2026-12-14', '09:00', ['1'])).toMatchObject({ reason: 'digit', destination: { type: 'queue', queueId: 8 } })
    expect(simulateIvr(config, line, { ...hours, exceptions: [] }, '+966111111111', '2026-12-14', '17:00', ['1']).reason).toBe('closed')
  })
  it('uses fallback only when total attempts are exhausted and accepts a later valid digit', () => {
    expect(simulateIvr(config, line, hours, '+966111111111', '2026-12-15', '10:00', ['9', '1']).destination).toEqual({ type: 'hangup' })
    const open = { ...hours, weekly: [{ day: 1, startMinute: 0, endMinute: 1440 }] }
    expect(simulateIvr(config, line, open, '+966111111111', '2026-12-15', '10:00', ['9', '1']).destination).toEqual({ type: 'queue', queueId: 8 })
    expect(simulateIvr(config, line, open, '+966111111111', '2026-12-15', '10:00', []).reason).toBe('fallback')
  })
  it('bypasses hours only when DID opts out and restores direct route after unbinding', () => {
    const always = { ...line, numbers: [{ ...line.numbers[0]!, followBusinessHours: false }] }
    expect(simulateIvr(config, always, hours, '+966111111111', '2026-12-14', '23:00', ['1']).reason).toBe('digit')
    expect(simulateIvr({ ...config, bindings: [] }, always, hours, '+966111111111', '2026-12-14', '23:00', []).destination).toEqual({ type: 'extension', extensionId: 9 })
  })
  it('uses the same fallback when audio is unavailable and refuses impossible local dates', () => {
    const open = { ...line, numbers: [{ ...line.numbers[0]!, followBusinessHours: false }] }
    expect(simulateIvr(config, open, hours, '+966111111111', '2026-12-14', '10:00', ['1'], false)).toMatchObject({ reason: 'media', destination: { type: 'hangup' }, path: ['did:2:+966111111111', 'menu:main', 'fallback:main'] })
    expect(simulateIvr(config, line, hours, '+966111111111', '2026-02-31', '10:00', ['1']).reason).toBe('invalid')
  })
  it('protects references in draft and active configs and rejects invalid local upload files', () => {
    expect(promptReferences(4, [config])).toEqual(['Main'])
    expect(promptReferences(7, [config])).toEqual(['closed'])
    expect(validatePromptFile({ name: 'greeting.mp3', size: 5 * 1024 * 1024 })).toBeNull()
    expect(validatePromptFile({ name: 'greeting.exe', size: 1 })).toBe('format')
    expect(validatePromptFile({ name: 'greeting.wav', size: 5 * 1024 * 1024 + 1 })).toBe('size')
  })
})
