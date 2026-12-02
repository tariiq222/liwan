import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { statusPillAttrs } from '@liwan/ui/app/utils/statusPill'
import type { Task } from '@liwan/contracts'
import { PRIORITY_ICON, PRIORITY_LABEL_KEY, PRIORITY_TONE } from '../../../../composables/taskState'
import { deadlineTagView } from '../taskDeadline'

const filename = resolve(import.meta.dirname, '../TaskCard.vue')

function makeTask(overrides: Partial<Task> = {}): Task {
  return {
    id: 42,
    name: 'إعداد التقرير الشهري',
    description_excerpt: '',
    project: { id: 7, name: 'بوابة العملاء' },
    state: 'in_progress',
    priority: '2',
    date_deadline: null,
    days_remaining: null,
    is_overdue: false,
    is_closed: false,
    personal_stage: null,
    stage: null,
    assignees: [],
    tags: [],
    subtask_count: 0,
    subtask_done_count: 0,
    attachment_count: 0,
    can_write: true,
    ...overrides,
  } as Task
}

async function renderCard(task: Task) {
  return renderShared(filename, { task, to: `/tasks/${task.id}` }, {}, {
    modules: {
      '@liwan/ui/app/utils/statusPill': { statusPillAttrs },
      './taskDeadline': { deadlineTagView },
      '@/composables/taskState': { PRIORITY_ICON, PRIORITY_LABEL_KEY, PRIORITY_TONE },
    },
    stubs: {
      ...DEFAULT_STUBS,
      SharedRecordNumber: Vue.defineComponent({ props: ['value'], setup: props => () => Vue.h('span', props.value) }),
      SharedProgress: Vue.defineComponent({ props: ['value', 'size', 'label'], setup: props => () => Vue.h('div', { 'data-shared-progress': '', 'data-value': props.value, 'data-size': props.size, 'aria-label': props.label }) }),
      SharedStatusBadge: Vue.defineComponent({ props: ['label'], setup: props => () => Vue.h('span', props.label) }),
      SharedPersonAvatar: Vue.defineComponent({ setup: () => () => Vue.h('span') }),
    },
  })
}

describe('TaskCard list counts', () => {
  it('renders SharedProgress and attachment count from list counts when present', async () => {
    const html = await renderCard(makeTask({ subtask_count: 4, subtask_done_count: 2, attachment_count: 3 }))
    expect(html).toContain('data-testid="card-subtasks"')
    expect(html).toContain('2 / 4')
    expect(html).toContain('data-shared-progress')
    expect(html).toContain('data-value="50"')
    expect(html).toContain('data-size="sm"')
    expect(html).toContain('data-testid="card-attachments"')
    expect(html).toContain('i-lucide-paperclip')
    expect(html).toContain('>3</span>')
  })

  it('omits subtask progress and attachment badge when counts are zero', async () => {
    const html = await renderCard(makeTask({ subtask_count: 0, subtask_done_count: 0, attachment_count: 0 }))
    expect(html).not.toContain('data-testid="card-subtasks"')
    expect(html).not.toContain('data-shared-progress')
    expect(html).not.toContain('data-testid="card-attachments"')
  })
})
