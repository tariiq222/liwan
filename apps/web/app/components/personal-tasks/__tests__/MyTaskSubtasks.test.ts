import { resolve } from 'node:path'
import { defineComponent, h } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

describe('personal subtask creation rights', () => {
  it.each([[true, false], [false, true]])('uses create=%s independently from write=%s', async (create, write) => {
    const html = await renderShared(resolve(import.meta.dirname, '../MyTaskSubtasks.vue'), { task: { id: 9, subtasks: [], allowed_actions: { write } } }, {}, {
      stubs: { SharedRecordSection: defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) }), SharedChecklist: defineComponent({ props: ['canAdd'], setup: props => () => h('div', { 'can-add': String(props.canAdd) }) }) },
      globals: { useAccess: () => ({ canPersonal: () => create }), useRoute: () => ({ fullPath: '/my-tasks/9' }), onBeforeUnmount: () => {} },
      modules: {
        '@/composables/useApi': { ApiError: Error },
        '@/composables/useMyTasks': { useCreateMyTask: () => ({ mutateAsync: vi.fn() }), useMyTaskTransition: () => ({ mutateAsync: vi.fn() }) },
      },
    })
    expect(html).toContain(`can-add="${create}"`)
  })
})
