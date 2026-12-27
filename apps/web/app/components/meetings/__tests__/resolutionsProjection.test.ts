import { readFileSync } from 'node:fs'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { expect, it } from 'vitest'
import { resolutionStateBadgeProps } from '../../../utils/meetingStatus'
import { filterMeetingResolutions, resolutionActions } from '../../../utils/meetingWorkspace'
import { richTextHasContent } from '../../../utils/richText'
import * as navigation from '../../../pages/__tests__/helpers/recordNavigation'

it('renders the current execution of previous resolutions rather than their frozen decision state', async () => {
  const filename = new URL('../MeetingResolutionsTab.vue', import.meta.url).pathname
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const js = (code: string) => ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  const script = compileScript(descriptor, { id: 'resolutions-projection' }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const props = { meetingId: 7, meeting: { can_edit: false, state: 'done', resolutions: [], previous_resolutions: [{ id: 5, meeting_id: 2, meeting_name: 'Previous meeting', name: 'Delivered work', state: 'open', execution_state: 'done', priority: '0', result: '', deadline: null, task_id: 31 }] } }
  const bindings = {
    ...navigation, FilterBar: {}, ApiError: Error, meetingKeys: {}, _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref, watch: Vue.watch,
    resolutionStateBadgeProps, resolutionActions, filterMeetingResolutions, richTextHasContent,
    useRoute: () => ({ query: {}, hash: '' }), useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true),
    useRecordPicker: () => ({ available: Vue.ref(false), query: { data: Vue.ref([]), isLoading: Vue.ref(false), error: Vue.ref(null) } }),
    useConvertResolution: () => ({ mutateAsync: async () => {}, isPending: Vue.ref(false) }), useResolutionAction: () => ({ mutateAsync: async () => {} }),
    useQueryClient: () => ({}), formatMeetingDate: () => '',
  }
  const component = new Function(...Object.keys(bindings), js(script))(...Object.values(bindings))
  const scope = Vue.effectScope()
  const state = scope.run(() => component.setup(props, { expose: () => {}, emit: () => {} }))
  const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'resolutions-projection', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
  const render = new Function('Vue', js(template.code))(Vue)
  const app = Vue.createSSRApp({ setup: () => ({ ...props, ...state }), render })
  const shell = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
  for (const name of ['SharedRecordSection', 'SharedEmptyState', 'NuxtLink', 'UIcon', 'UButton', 'UInput', 'USelect', 'FilterBar', 'UAlert', 'SharedRichText', 'SharedInlineConfirm', 'USelectMenu', 'UFormField', 'SharedSubCard']) app.component(name, shell)
  app.component('SharedStatusBadge', Vue.defineComponent({ props: ['label'], setup: props => () => Vue.h('span', { 'data-status-badge': '' }, String(props.label)) }))
  const html = await renderToString(app)
  expect(html).toContain('meetingsUi.resolutionState.done')
  expect(html).not.toContain('meetingsUi.resolutionState.open')
  scope.stop()
})
