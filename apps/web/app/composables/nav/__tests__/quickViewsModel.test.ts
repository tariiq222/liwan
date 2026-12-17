import { describe, expect, it } from 'vitest'
import { quickViewsModel, type QuickViewsModel } from '../quickViewsModel'

const ALL = () => true

function model(path: string, query: Record<string, unknown> = {}, can: (capability: string) => boolean = ALL): QuickViewsModel {
  return quickViewsModel({ path, query, can })
}
const ids = (items: Array<{ id: string }>) => items.map(item => item.id)
const activeIds = (items: Array<{ id: string; active: boolean }>) => items.filter(item => item.active).map(item => item.id)

describe('pages whose presets live in the page', () => {
  it('shows no views on the projects and tasks pages: their presets are chips and filters of the page', () => {
    for (const path of ['/projects', '/projects/12', '/projects/dashboard', '/tasks', '/tasks/new', '/projects/12/tasks']) expect(model(path), path).toEqual({ views: [] })
  })
})

describe('meetings quick views', () => {
  it('lists presets on the meetings list only', () => {
    const list = model('/meetings', { state: 'confirmed' })
    expect(ids(list.views)).toEqual(['mine', 'draft', 'confirmed', 'done'])
    expect(activeIds(list.views)).toEqual(['confirmed'])
    for (const path of ['/meetings/calendar', '/meetings/series', '/meetings/follow-up']) expect(model(path).views).toEqual([])
  })
})

describe('other modules', () => {
  it('shows nothing on HR pages, whose lists carry their own filters', () => {
    for (const path of ['/hr', '/hr/departments', '/hr/leave', '/hr/employees/3']) expect(model(path), path).toEqual({ views: [] })
  })

  it('offers the archived documents as a view, lit by its query, only with the archive right', () => {
    expect(ids(model('/documents').views)).toEqual(['archived-documents'])
    expect(activeIds(model('/documents', { archived: '1' }).views)).toEqual(['archived-documents'])
    expect(model('/documents', {}, () => false).views).toEqual([])
  })

  it('lists user status presets', () => {
    const users = model('/settings/team/users', { status: 'stopped' })
    expect(ids(users.views)).toEqual(['active', 'stopped'])
    expect(activeIds(users.views)).toEqual(['stopped'])
    for (const path of ['/settings/team/roles', '/settings/team/access-log', '/operations']) expect(model(path)).toEqual({ views: [] })
  })

  it('has nothing for chat, the assistant, my to-dos or the home page', () => {
    for (const path of ['/chat', '/chat/new', '/ai', '/my-tasks', '/']) expect(model(path)).toEqual({ views: [] })
  })
})
