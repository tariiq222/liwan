import { resolve } from 'node:path'
import * as Vue from 'vue'
import { expect, it } from 'vitest'
import { loadShared } from '../../../../../../packages/ui/test/helpers/renderShared'
import { activeSubscription } from '../../../../stories/subscriptions/subscriptionsFixtures'
import * as draft from '../../../composables/subscriptions/subscriptionsDraft'
import * as errors from '../../../composables/subscriptions/subscriptionsErrors'
import { ApiError } from '../../../composables/useApi'
import { saveErrorMessage } from '../../../utils/formFeedback'

type Node = { tag?: string; props: Record<string, any>; children: Node[]; text: string }
const node = (tag?: string, text = ''): Node => ({ tag, props: {}, children: [], text })
const renderer = Vue.createRenderer<Node, Node>({
  createElement: tag => node(tag), createText: text => node(undefined, text), createComment: () => node(),
  insert: (child, parent) => { parent.children.push(child) }, remove: () => {},
  patchProp: (element, key, _old, value) => { element.props[key] = value },
  setText: (element, text) => { element.text = text }, setElementText: (element, text) => { element.text = text },
  parentNode: () => null, nextSibling: () => null,
})
const find = (root: Node, predicate: (item: Node) => boolean): Node | undefined => predicate(root) ? root : root.children.map(child => find(child, predicate)).find(Boolean)
it('sends the initial line review after a refetch and locks retries on a conflict', async () => {
  const state = Vue.ref(activeSubscription)
  const sent: any[] = []
  const component = loadShared(resolve(import.meta.dirname, '../SubscriptionsLinesEditPanel.vue'), {
    modules: {
      '@/utils/formFeedback': { saveErrorMessage }, '@/composables/subscriptions/subscriptionsDraft': draft,
      '@/composables/subscriptions/subscriptionsErrors': errors,
      '@/composables/subscriptions/useSubscriptions': { useSubscriptionAction: () => ({ isPending: Vue.ref(false), mutateAsync: async (input: unknown) => { sent.push(input); throw new ApiError(409, 'conflict', 'changed', undefined, { reason: 'revision_changed' }) } }) },
      './SubscriptionsLinesEditor.vue': { __esModule: true, default: Vue.defineComponent({ setup: () => () => null }) },
    },
  })
  const app = renderer.createApp({ setup: () => () => Vue.h(component, { subscription: state.value }) })
  const section = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('section', slots.default?.()) })
  for (const tag of ['SharedSubCard', 'UFormField', 'SharedFormActions']) app.component(tag, section)
  app.component('UTextarea', Vue.defineComponent({ setup: (_, { emit }) => () => Vue.h('textarea', { onType: (value: string) => emit('update:modelValue', value) }) }))
  app.component('UButton', Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('button', attrs) }))
  const root = node(); app.mount(root)
  state.value = { ...activeSubscription, revision: activeSubscription.revision + 1, lines: activeSubscription.lines.map(line => ({ ...line, unit_price: line.unit_price + 1 })) }
  await Vue.nextTick()
  find(root, item => item.tag === 'textarea')!.props.onType('reviewed proposal')
  await Vue.nextTick()
  const submit = () => find(root, item => item.tag === 'form')!.props.onSubmit({ preventDefault() {} })
  await submit(); await Vue.nextTick()
  expect(sent).toHaveLength(1)
  expect(sent[0].body.expected_revision).toBe(activeSubscription.revision)
  expect(sent[0].body.expected_lines[0].unit_price).toBe(90)
  expect(find(root, item => item.props['data-testid'] === 'subscriptions-panel-lines-save')!.props.disabled).toBe(true)
  await submit()
  expect(sent).toHaveLength(1)
  app.unmount()
})
