import { describe, expect, it } from 'vitest'
import { pinnedApplications, railPinsOwner, resolveRailPins, savedRailPins, toggleRailPin } from '../railPins'
import type { ShellRailModel } from '../sidebarModel'

const apps = ['tasks', 'projects', 'crm', 'chat', 'hr', 'finance', 'inbox']
const item = (id: string) => ({ id, labelKey: id, icon: 'i-lucide-box', to: `/${id}` })
const rail = (): ShellRailModel => {
  const applications = apps.map(item)
  return { core: [item('home'), item('meetings')], base: [item('documents'), item('operations')], applications, unpinned: [item('ai')], utility: [item('settings')], all: applications }
}

describe('rail pins', () => {
  it('starts an unsaved demo empty while preserving saved choices and filtering revoked apps', () => {
    expect(resolveRailPins(apps, null, true)).toEqual([])
    expect(resolveRailPins(apps, [], true)).toEqual([])
    expect(resolveRailPins(['hr'], ['finance', 'hr', 'hr'], true)).toEqual(['hr'])
    expect(resolveRailPins(apps, savedRailPins({ owner: '1:2', ids: ['hr'] }, '1:3'), true)).toEqual([])
  })
  it('starts someone who never pinned with every permitted application', () => {
    expect(resolveRailPins(apps.slice(0, 3), null)).toEqual(['tasks', 'projects', 'crm'])
    expect(resolveRailPins(apps, null)).toEqual(apps)
  })
  it('keeps a saved empty choice, drops lost permissions and duplicates, and keeps every other pin', () => {
    expect(resolveRailPins(apps, [])).toEqual([])
    expect(resolveRailPins(['tasks'], ['finance', 'tasks', 'tasks'])).toEqual(['tasks'])
    expect(resolveRailPins([...apps, 'appointments'], [...apps, 'appointments'])).toHaveLength(apps.length + 1)
  })
  it('ignores pins saved by another person or company', () => {
    const cookie = { owner: railPinsOwner(1, 2)!, ids: ['hr'] }
    expect(savedRailPins(cookie, '1:2')).toEqual(['hr'])
    expect(savedRailPins(cookie, '1:3')).toBeNull()
    expect(savedRailPins(cookie, null)).toBeNull()
    expect(railPinsOwner(undefined, 2)).toBeNull()
  })
  it('toggles a pin without a limit', () => {
    expect(toggleRailPin(['tasks'], 'hr')).toEqual(['tasks', 'hr'])
    expect(toggleRailPin(['tasks', 'hr'], 'tasks')).toEqual(['hr'])
    expect(toggleRailPin(apps.slice(0, 6), 'inbox')).toEqual(apps)
  })
  it('lists only the pinned applications in manifest order, never a core application, settings or an unpinned application', () => {
    const list = pinnedApplications(rail(), ['hr', 'tasks', 'meetings'])
    expect(list.map(entry => entry.id)).toEqual(['tasks', 'hr'])
    expect(pinnedApplications(rail(), [])).toEqual([])
  })
  it('keeps a stored pin of a base application out of the pins and the list', () => {
    expect(resolveRailPins(apps, ['operations', 'documents', 'hr'])).toEqual(['hr'])
    expect(pinnedApplications(rail(), ['operations', 'documents', 'hr']).map(entry => entry.id)).toEqual(['hr'])
  })
})
