import { describe, expect, it } from 'vitest'
import {
  ProjectScheduleSchema, FinanceEntryListSchema, MilestoneListSchema, ProjectCharterReferenceListSchema, ProjectRaciListSchema,
  ProjectRegisterListSchema, ProjectStakeholderListSchema, TaskListSchema, TimelinePageSchema,
} from '@liwan/contracts'
// the preview module is plain ESM shared with the mock server, so its inferred types are cast loose below
import { pmoPreviewData } from '../../../e2e/pmo-ui-preview-data.mjs'
import { projectsPreviewData } from '../../../e2e/projects-ui-preview-data.mjs'

const CURRENCY = { id: 1, name: 'SAR', symbol: 'ر.س', decimal_places: 2 }
const TASKS = [101, 102, 103, 104].map(id => ({
  id, name: `مهمة ${id}`, description_excerpt: '', subtask_count: 0, subtask_done_count: 0, attachment_count: 0, project: { id: 1, name: 'مشروع ألفا' }, state: 'in_progress', priority: '1', date_deadline: '2035-01-15',
  days_remaining: 120, is_overdue: false, is_closed: false, personal_stage: null, stage: { id: 11, name: 'جديد' },
  assignees: [{ id: 2, name: 'Admin' }], tags: [], can_write: true, can_approve: true, allowed_transitions: ['done'],
}))
const preview = pmoPreviewData as unknown as (path: string, url: URL, ctx: Record<string, unknown>) => any
const get = (path: string) => {
  const url = new URL(`http://x${path}`)
  return preview(url.pathname, url, { PROJECTS: [], TASKS, CURRENCY })
}
// The projects preview module reads the pilot fixtures too; `projectDetail` and `reportRow` serve other routes only.
// Like the mock server it is called with the route path and the full URL apart, since the module matches on the path.
const projectsPreview = (path: string, { query = '', projects = [] }: { query?: string; projects?: unknown[] } = {}) => projectsPreviewData(
  path, new URL(`${path}${query}`, 'http://localhost'),
  { PROJECTS: projects, TASKS, CURRENCY, projectDetail: () => null, reportRow: (project: unknown) => project },
)

describe('the PMO preview fixtures parse with the wire contracts', () => {
  it.each([
    ['/api/v1/projects/2/milestones', MilestoneListSchema, 3],
    ['/api/v1/projects/2/stakeholders', ProjectStakeholderListSchema, 3],
    ['/api/v1/projects/2/register', ProjectRegisterListSchema, 3],
    ['/api/v1/projects/2/raci', ProjectRaciListSchema, 3],
    ['/api/v1/projects/2/finance', FinanceEntryListSchema, 4],
    ['/api/v1/projects/3/milestones', MilestoneListSchema, 3],
    ['/api/v1/projects/3/stakeholders', ProjectStakeholderListSchema, 3],
    ['/api/v1/projects/3/register', ProjectRegisterListSchema, 3],
    ['/api/v1/projects/3/raci', ProjectRaciListSchema, 3],
    ['/api/v1/projects/3/finance', FinanceEntryListSchema, 4],
    ['/api/v1/project-charter/catalogs/owning-units?active=all', ProjectCharterReferenceListSchema, 3],
    ['/api/v1/tasks/archived', TaskListSchema, 3],
    ['/api/v1/project-charter/catalogs/types?active=all', ProjectCharterReferenceListSchema, 3],
  ] as const)('%s', (path, schema, count) => {
    const body = get(path)
    const parsed = schema.parse(body)
    expect(Array.isArray(parsed) ? parsed : parsed.items).toHaveLength(count)
  })

  it('project 3 is read-only and project 2 manages', () => {
    expect(get('/api/v1/projects/2/register').can_manage).toBe(true)
    expect(get('/api/v1/projects/3/register').can_manage).toBe(false)
    expect(get('/api/v1/projects/3/finance').can_manage).toBe(false)
    expect(get('/api/v1/projects/3/stakeholders').can_manage).toBe(false)
    expect(get('/api/v1/projects/3/raci').can_manage).toBe(false)
  })

  it('leaves everything else to the pilot module', () => {
    expect(get('/api/v1/projects/1/register')).toBeUndefined()
    expect(get('/api/v1/people')).toBeUndefined()
  })

  it('hides the inactive catalog item unless asked for', () => {
    expect(get('/api/v1/project-charter/catalogs/types').items).toHaveLength(2)
  })
})

describe('schedule fixture capabilities', () => {
  it.each([[2, true], [3, false]] as const)('project %i carries can_manage=%s through its schedule', (projectId, canManage) => {
    const result = projectsPreview(`/api/v1/projects/${projectId}/schedule`, { projects: [{ id: 2, can_manage: true }, { id: 3, can_manage: false }] })
    expect(ProjectScheduleSchema.parse(result).can_manage).toBe(canManage)
  })
})

describe('task timeline preview page', () => {
  const page = (query: string) => projectsPreview('/api/v1/tasks/8/timeline', { query })

  it.each([
    ['', ['comment', 'tracking'], 2],
    ['?kind=', ['comment', 'tracking'], 2],
  ] as const)('`%s` keeps both branches of the conversation', (query, kinds, total) => {
    const body = TimelinePageSchema.parse(page(query))
    expect(body.items.map(item => item.kind)).toEqual(kinds)
    expect(body.total).toBe(total)
  })

  it.each([
    ['?kind=comment', ['comment'], 1],
    ['?kind=tracking', ['tracking'], 1],
  ] as const)('`%s` keeps one branch of the conversation and counts it alone', (query, kinds, total) => {
    const body = TimelinePageSchema.parse(page(query))
    expect(body.items.map(item => item.kind)).toEqual(kinds)
    expect(body.total).toBe(total)
  })

  it.each([
    ['?kind=tracking&limit=1&offset=0', ['tracking'], 1],
    ['?kind=comment&limit=1&offset=1', [], 1],
  ] as const)('pages inside the kept branch for `%s`', (query, kinds, total) => {
    const body = TimelinePageSchema.parse(page(query))
    expect(body.items.map(item => item.kind)).toEqual(kinds)
    expect(body.total).toBe(total)
  })
})
