import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import type { TaskDetail } from '@liwan/contracts'
import ts from 'typescript'
import * as Vue from 'vue'
import { computed, createSSRApp, defineComponent, h, nextTick, ref, watch, type RenderFunction } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../../composables/useApi'

const filename = resolve(dirname(fileURLToPath(import.meta.url)), '../TaskCompletionApproval.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const transpile = (code: string) => ts.transpileModule(code, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
}).outputText
const render = new Function('Vue', transpile(compileTemplate({
  source: descriptor.template!.content,
  filename,
  id: 'task-completion',
  compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] },
}).code))(Vue) as RenderFunction
const scriptCode = transpile(compileScript(descriptor, { id: 'task-completion' }).content
  .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
  .replace('export default', 'return'))

const Passthrough = defineComponent({
  inheritAttrs: false,
  setup(_, { slots, attrs }) {
    return () => h('div', attrs, slots.default?.())
  },
})

const base: TaskDetail = {
  id: 1, name: 'Task', description_excerpt: '', subtask_count: 0, subtask_done_count: 0, attachment_count: 0, project: { id: 4, name: 'Project' }, state: 'in_progress', priority: '0',
  date_deadline: null, days_remaining: null, is_overdue: false, is_closed: false, personal_stage: null,
  stage: null, assignees: [], tags: [], planned_start: null, deliverables: [], description_html: '', allocated_hours: 0, age_days: 0,
  cycle_days: null, subtasks: [], depends_on: [], attachments: [], can_write: true, can_approve: false,
  created_at: '2030-01-01T00:00:00Z', updated_at: '2030-01-01T00:00:00Z', milestone: null,
  allowed_transitions: ['waiting', 'cancelled'], allowed_actions: ['read', 'write'],
  completion_pending: false, completion_revision: 1, completion_return_note: null,
  completion_policy: 'project_manager', completion_approver: { id: 4, name: 'Manager' },
  completion_blocked_reason: null, progress_method: 'binary', percent_complete: 0, can_read_project: true, planning_enabled: true, can_manage_dependencies: false,
}

function mountApproval(task: TaskDetail) {
  const toast = { add: vi.fn() }
  const invalidateQueries = vi.fn(async () => {})
  const requestCompletion = vi.fn(async () => ({}))
  const acceptCompletion = vi.fn(async () => ({}))
  const returnCompletion = vi.fn(async () => ({}))
  const withdrawCompletion = vi.fn(async () => ({}))
  const bindings = {
    _defineComponent: defineComponent,
    computed,
    ref,
    watch,
    ApiError,
    taskKeys: { detail: (id: number) => ['task', id] },
    useI18n: () => ({ t: (key: string) => key }),
    useHydrated: () => ref(true),
    useToast: () => toast,
    useQueryClient: () => ({ invalidateQueries }),
    useRequestTaskCompletion: () => ({ mutateAsync: requestCompletion, isPending: ref(false) }),
    useAcceptTaskCompletion: () => ({ mutateAsync: acceptCompletion, isPending: ref(false) }),
    useReturnTaskCompletion: () => ({ mutateAsync: returnCompletion, isPending: ref(false) }),
    useWithdrawTaskCompletion: () => ({ mutateAsync: withdrawCompletion, isPending: ref(false) }),
  }
  const component = new Function(...Object.keys(bindings), scriptCode)(...Object.values(bindings))
  const scope = Vue.effectScope()
  const props = Vue.reactive({ task })
  const state = scope.run(() => component.setup(props, { expose: () => {}, emit: () => {} }))
  async function html() {
    const app = createSSRApp(defineComponent({ setup: () => ({ ...props, ...state }), render }))
    for (const name of ['UButton', 'UAlert', 'UTextarea', 'UFormField', 'SharedRecordSection']) app.component(name, Passthrough)
    return renderToString(app)
  }
  return { state, html, toast, returnCompletion, stop: () => scope.stop() }
}

describe('TaskCompletionApproval production template', () => {
  it('shows blocked reason while pending and offers withdraw without guessing roles', async () => {
    const view = mountApproval({
      ...base,
      completion_pending: true,
      completion_blocked_reason: 'reviewer_ineligible',
      allowed_actions: ['read', 'write', 'withdraw_completion'],
    })
    const html = await view.html()
    expect(html).toContain('data-testid="task-completion-blocked"')
    expect(html).toContain('tasks.completion.reviewerIneligible')
    expect(html).toContain('tasks.completion.contactManager')
    expect(html).toContain('data-testid="task-completion-withdraw"')
    expect(html).not.toContain('data-testid="task-completion-accept"')
    expect(html).not.toContain('data-testid="task-completion-request"')
    view.stop()
  })

  it('renders accept and neutral/outline return from separate allowed actions', async () => {
    const view = mountApproval({
      ...base,
      completion_pending: true,
      allowed_actions: ['read', 'accept_completion', 'return_completion'],
    })
    const html = await view.html()
    expect(html).toContain('data-testid="task-completion-accept"')
    expect(html).toContain('data-testid="task-completion-return"')
    expect(html).toMatch(/color="neutral"[^>]*variant="outline"[^>]*data-testid="task-completion-return"/)
    expect(html).toContain('data-testid="task-completion-note"')
    view.stop()
  })

  it('validates a blank return note, clears the error on typing, and submits a trimmed note', async () => {
    const view = mountApproval({
      ...base,
      completion_pending: true,
      completion_revision: 3,
      allowed_actions: ['read', 'return_completion'],
    })
    view.state.note.value = '   '
    await view.state.returnTask()
    expect(view.state.noteError.value).toBe('tasks.completion.noteRequired')
    expect(view.returnCompletion).not.toHaveBeenCalled()
    expect(await view.html()).toContain('error="tasks.completion.noteRequired"')

    view.state.note.value = '  Needs acceptance criteria  '
    await nextTick()
    expect(view.state.noteError.value).toBe('')

    await view.state.returnTask()
    expect(view.returnCompletion).toHaveBeenCalledExactlyOnceWith({ id: 1, revision: 3, note: 'Needs acceptance criteria' })
    expect(view.state.note.value).toBe('')
    expect(view.toast.add).toHaveBeenCalledWith({ title: 'tasks.completion.done.returned', color: 'success' })
    view.stop()
  })

  it('does not show the request hint on a closed task', async () => {
    const view = mountApproval({
      ...base,
      state: 'done',
      is_closed: true,
      completion_policy: 'project_manager',
      allowed_actions: ['read'],
    })
    expect(await view.html()).not.toContain('tasks.completion.hint')
    view.stop()
  })
})
