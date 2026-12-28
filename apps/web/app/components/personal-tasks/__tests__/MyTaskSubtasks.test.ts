import { resolve } from 'node:path'
import { defineComponent, h } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

describe('personal subtask creation rights', () => {
  it.each([
    { create: true, write: false, unarchive: false, canAdd: true },
    { create: false, write: true, unarchive: false, canAdd: false },
    { create: true, write: false, unarchive: true, canAdd: false },
  ])('offers a new subtask as $canAdd for create=$create, write=$write, archived=$unarchive', async ({ create, write, unarchive, canAdd }) => {
    const html = await renderShared(resolve(import.meta.dirname, '../MyTaskSubtasks.vue'), { task: { id: 9, subtasks: [], allowed_actions: { write, unarchive } } }, {}, {
      stubs: { SharedRecordSection: defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) }), SharedChecklist: defineComponent({ props: ['canAdd'], setup: props => () => h('div', { 'can-add': String(props.canAdd) }) }) },
      globals: { useAccess: () => ({ can: () => create, canPersonal: () => !create }), useRoute: () => ({ fullPath: '/my-tasks/9' }), onBeforeUnmount: () => {} },
      modules: {
        '@/composables/useApi': { ApiError: Error },
        '@/composables/useMyTasks': { useCreateMyTask: () => ({ mutateAsync: vi.fn() }), useMyTaskTransition: () => ({ mutateAsync: vi.fn() }) },
      },
    })
    expect(html).toContain(`can-add="${canAdd}"`)
  })
})
