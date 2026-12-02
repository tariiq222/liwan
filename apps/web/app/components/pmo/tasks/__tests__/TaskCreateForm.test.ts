import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as policy from '../../../../utils/taskCreatePolicy'
import { isDirtySnapshot } from '../../../../lib/formDirty'
import { validateTaskDates } from '../../../../utils/projectDateBounds'
import { ApiError } from '../../../../composables/useApi'
import { deadlineFromDay, scheduledDeadlineFromDay } from '../taskDeadline'
import { loadSetup, useRiyadhTimezone } from './harness'

function load(planning = false, props: Record<string, unknown> = { projectId: 7, mode: 'project' }) {
  const mutate = vi.fn(async () => ({ id: 8 }))
  let milestoneId: any
  const project = Vue.ref({ id: 7, can_manage: true, date_start: null, date_end: null, tools: { planning: { enabled: planning } } })
  const bindings = {
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, nextTick: Vue.nextTick,
    ...policy, isDirtySnapshot, validateTaskDates, ApiError, deadlineFromDay, scheduledDeadlineFromDay,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true), useAccess: () => ({ can: () => true }), useToast: () => ({ add: vi.fn() }),
    useProjects: () => ({ data: Vue.ref([{ id: 7, name: 'Alpha' }]), isLoading: Vue.ref(false) }),
    useProject: () => ({ data: project, isLoading: Vue.ref(false), error: Vue.ref(null) }),
    useMilestones: (id: any) => {
      milestoneId = id
      return { data: Vue.ref([{ id: 2, name: 'Legacy', start_date: '2030-01-01', deadline: '2030-02-01' }]), isLoading: Vue.ref(false), error: Vue.ref(null) }
    },
    useCreateTask: () => ({ mutateAsync: mutate, isPending: Vue.ref(false) }),
    useUpdateTask: () => ({ mutateAsync: vi.fn() }),
    useTransitionTask: () => ({ mutateAsync: vi.fn() }),
  }
  const { state, stop } = loadSetup(import.meta.dirname, '../TaskCreateForm.vue', 'task-create', bindings, props)
  return { state, mutate, project, milestoneId, stop }
}

describe('basic project task creation', () => {
  useRiyadhTimezone()
  // A test may switch the zone; the next one must find the suite's zone again, pass or fail.
  afterEach(() => { process.env.TZ = 'Asia/Riyadh' })

  it('suppresses milestone requests and requirements when planning is off', async () => {
    const v = load()
    expect(v.milestoneId.value).toBeNull()
    v.state.name.value = 'Basic work'
    v.state.dateDeadline.value = '2030-03-01'
    await v.state.submit()
    expect(v.mutate).toHaveBeenCalledExactlyOnceWith({ name: 'Basic work', project_id: 7, date_deadline: '2030-03-01T20:59:00Z' })
    v.stop()
  })

  it('retains schedule draft values but omits them after policy changes', async () => {
    const v = load(true)
    v.state.name.value = 'Keep draft'
    v.state.plannedStart.value = '2030-01-10'
    v.project.value.tools.planning.enabled = false
    await v.state.submit()
    expect(v.state.plannedStart.value).toBe('2030-01-10')
    expect(v.mutate).toHaveBeenCalledExactlyOnceWith({ name: 'Keep draft', project_id: 7 })
    v.stop()
  })

  it('checks the milestone bounds against the picked day in a zone west of UTC', () => {
    process.env.TZ = 'America/New_York'
    const v = load(true)
    v.state.selectedMilestoneId.value = 2
    v.state.dateDeadline.value = '2030-02-01'
    expect(v.state.dateError.value).toBeNull()
    v.state.dateDeadline.value = '2030-02-02'
    expect(v.state.dateError.value).toBe('task.deadlineOutsideMilestone')
    v.stop()
  })

  it('sends a scheduled deadline that stays on the picked day in UTC and locally, west of UTC', async () => {
    process.env.TZ = 'America/New_York'
    const v = load(true)
    v.state.name.value = 'Scheduled work'
    v.state.selectedMilestoneId.value = 2
    v.state.plannedStart.value = '2030-01-10'
    v.state.dateDeadline.value = '2030-02-01'
    await v.state.submit()
    expect(v.mutate).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ planned_start: '2030-01-10', date_deadline: '2030-02-01T23:59:00Z' }))
    v.stop()
  })

  it('sends the picked last day of a milestone on that day when no start is planned, in a zone west of UTC', async () => {
    process.env.TZ = 'America/New_York'
    const v = load(true, {})
    v.state.name.value = 'Last day work'
    v.state.selectedMilestoneId.value = 2
    v.state.dateDeadline.value = '2030-02-01'
    await v.state.submit()
    expect(v.mutate).toHaveBeenCalledExactlyOnceWith({ name: 'Last day work', project_id: 7, milestone_id: 2, date_deadline: '2030-02-01T23:59:00Z' })
    v.stop()
  })

  it.each([
    ['Asia/Riyadh', '2030-02-01T20:59:00Z'],
    ['America/New_York', '2030-02-01T23:59:00Z'],
  ])('keeps the picked day in the UTC date and the local date of a scheduled task in %s', async (zone, sent) => {
    process.env.TZ = zone
    const v = load(true, {})
    v.state.name.value = 'Zone work'
    v.state.selectedMilestoneId.value = 2
    v.state.dateDeadline.value = '2030-02-01'
    await v.state.submit()
    const [{ date_deadline }] = v.mutate.mock.calls[0] as unknown as [{ date_deadline: string }]
    expect(date_deadline).toBe(sent)
    expect(date_deadline.slice(0, 10)).toBe('2030-02-01')
    const local = new Date(date_deadline)
    expect([local.getFullYear(), local.getMonth() + 1, local.getDate()]).toEqual([2030, 2, 1])
    v.stop()
  })
})
