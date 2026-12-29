import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, pageStateStub, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import { useMeetingFormFeedback } from '../../../composables/useMeetingFormFeedback'
import { MEETING_LIST_PATHS } from '../../../modules/meetings/navigation'
import * as listFormat from '../../../utils/listFormat'
import * as meetingEditorContext from '../../../utils/meetingEditorContext'
import * as meetingMinutesForm from '../../../utils/meetingMinutesForm'
import * as htmlText from '../../../utils/htmlText'
import * as recordListOrigin from '../../../utils/recordListOrigin'
import * as routeParams from '../../../utils/routeParams'

const app = resolve(import.meta.dirname, '../../..')
const box = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const field = Vue.defineComponent({ inheritAttrs: false, props: ['label'], setup: (props, { slots }) => () => Vue.h('div', [Vue.h('label', props.label), slots.default?.()]) })
const resolution = {
  id: 9, name: 'Follow up', deadline: '2026-09-10', priority: '1', state: 'open', responsible: null, result: '',
  can_edit_decision: true, can_update_execution: true,
}
const meeting = { id: 7, name: 'Weekly review', state: 'confirmed', can_edit: true, organizer: null, secretary: null, attendees: [], resolutions: [resolution] }

async function render(file: string, canPick: boolean) {
  const mutation = () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false), error: Vue.ref(null) })
  const topic = { key: 'plan', title: 'Plan', discussion: '', project_id: null, resolution_ids: [] }
  return renderShared(resolve(app, file), { modelValue: { ...meetingMinutesForm.createMeetingMinutesForm(), topics: [topic] }, meeting }, {}, {
    globals: {
      useRecordPickerAvailable: () => Vue.computed(() => canPick),
      useRoute: () => ({ params: { id: '7', resolutionId: '9' }, query: {}, hash: '', path: '/meetings/7' }),
      useRouter: () => ({ replace: vi.fn() }),
      useRecordListPaths: () => Vue.ref([]),
      useMeetingFormFeedback,
      navigateTo: vi.fn(),
    },
    modules: {
      '@/components/meetings/MeetingProjectFilter.vue': { __esModule: true, default: box },
      '@/components/shared/form/DescriptionEditor.vue': { __esModule: true, default: box },
      '@/composables/useApi': { ApiError },
      '@/composables/useMeetings': {
        useMeeting: () => ({ data: Vue.ref(meeting), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
        useCreateResolution: mutation,
        usePatchResolution: mutation,
      },
      '@/lib/vueQuerySsr': { useSsrQuerySeed: () => {} },
      '@/modules/meetings/navigation': { MEETING_LIST_PATHS },
      '@/utils/listFormat': listFormat,
      '@/utils/meetingEditorContext': meetingEditorContext,
      '@/utils/meetingMinutesForm': meetingMinutesForm,
      '@/utils/htmlText': htmlText,
      '@/utils/recordListOrigin': recordListOrigin,
      '@/utils/routeParams': routeParams,
    },
    stubs: {
      ...DEFAULT_STUBS,
      SharedPageState: pageStateStub,
      UFormField: field,
      ...Object.fromEntries(['SharedActionModal', 'SharedPageContainer', 'SharedFormSection', 'SharedRecordSection', 'SharedSubCard'].map(name => [name, box])),
    },
  })
}

describe('project field of the meeting forms', () => {
  it.each([
    'components/meetings/MeetingMinutesForm.vue',
    'pages/meetings/[id]/resolutions/new.vue',
    'pages/meetings/[id]/resolutions/[resolutionId]/edit.vue',
  ])('leaves no empty project label for a user who cannot read projects in %s', async (file) => {
    expect(await render(file, true)).toContain('<label>meetingMinutesForm.project</label>')
    expect(await render(file, false)).not.toContain('meetingMinutesForm.project')
  })
})
