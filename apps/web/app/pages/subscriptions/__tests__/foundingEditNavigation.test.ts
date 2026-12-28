import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import * as VueRouter from 'vue-router'
import { expect, it } from 'vitest'
import { AdminLoginSchema, WorkspaceSlugSchema } from '@liwan/contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { createHostNode, findNode, findNodes, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { foundingSubscription } from '../../../../stories/subscriptions/subscriptionsFixtures'
import { vueBindings } from '../../../../tests/vueBindings'
import { ApiError } from '../../../composables/useApi'
import { SUBSCRIPTION_REASON_MAX } from '../../../composables/subscriptions/subscriptionsDraft'
import { subscriptionFormField, subscriptionRefusalKey } from '../../../composables/subscriptions/subscriptionsErrors'

function compiled(filename: string, bindings: Record<string, unknown>) {
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: filename, inlineTemplate: true }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace(/import\.meta\.client/g, 'false').replace('export default', 'return')
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const globals = { ...vueBindings, ...Object.fromEntries(Object.entries(vueBindings).map(([key, value]) => [`_${key}`, value])), ...bindings }
  return new Function(...Object.keys(globals), code)(...Object.values(globals)) as Vue.Component
}

it('blocks a dirty edit ID change, retains input on stay, then opens the other record only after discard', async () => {
  const router = VueRouter.createRouter({ history: VueRouter.createMemoryHistory(), routes: [] })
  const Unsaved = compiled(resolve(import.meta.dirname, '../../../../../../packages/ui/app/components/shared/form/UnsavedChanges.vue'), {
    onBeforeRouteLeave: VueRouter.onBeforeRouteLeave, onBeforeRouteUpdate: VueRouter.onBeforeRouteUpdate,
    onMounted: () => {}, onBeforeUnmount: () => {}, navigateTo: (path: string) => router.push(path),
  })
  const Page = compiled(resolve(import.meta.dirname, '../[id]/edit.vue'), {
    AdminLoginSchema, WorkspaceSlugSchema, safeReturnTo, ApiError, SUBSCRIPTION_REASON_MAX, subscriptionFormField, subscriptionRefusalKey,
    focusFormField: () => false, saveErrorMessage: () => 'failed', useRoute: VueRouter.useRoute,
    useI18n: () => ({ t: (key: string) => key }), useAccess: () => ({ can: () => true }), useHydrated: () => Vue.ref(true),
    useSubscription: (id: Vue.Ref<number>) => ({ data: Vue.computed(() => ({ ...foundingSubscription, id: id.value, admin: { name: 'Sara', login: `admin${id.value}@example.com` } })), error: Vue.ref(null), isLoading: Vue.ref(false) }),
    useEditSubscription: () => ({ isPending: Vue.ref(false) }),
  })
  router.addRoute({ path: '/subscriptions/:id/edit', component: Page })
  await router.push('/subscriptions/3/edit')
  const app = hostRenderer.createApp({ render: () => Vue.h(VueRouter.RouterView, {}, { default: ({ Component, route }: { Component: Vue.VNode; route: { path: string } }) => Component && Vue.cloneVNode(Component, { key: route.path }) }) })
  const passthrough = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
  for (const name of ['SharedRecordPage', 'SharedPageState', 'SharedFormSection', 'SharedFormActions', 'UFormField', 'UButton']) app.component(name, passthrough)
  for (const name of ['SharedErrorSummary', 'SharedForbiddenState', 'UAlert']) app.component(name, { render: () => null })
  app.component('UInput', Vue.defineComponent({ inheritAttrs: false, props: ['modelValue'], emits: ['update:modelValue'], setup: (props, { attrs, emit }) => () => Vue.h('input', { ...attrs, value: props.modelValue, onType: (value: string) => emit('update:modelValue', value) }) }))
  app.component('UTextarea', passthrough)
  app.component('SharedUnsavedChanges', Unsaved)
  app.component('UModal', Vue.defineComponent({ props: ['open', 'content'], setup: (props, { slots }) => () => props.open ? Vue.h('div', props.content, slots.footer?.()) : null }))
  app.config.globalProperties.$t = (key: string) => key
  app.use(router)
  const host = createHostNode()
  app.mount(host)
  try {
    const input = () => findNode(host, node => node.props['data-testid'] === 'subscriptions-edit-login')!
    const dialog = () => findNode(host, node => node.props['data-testid'] === 'unsaved-changes-dialog')
    const type = input().props.onType as (value: string) => void
    type('draft@example.com')
    await Vue.nextTick()
    await router.push('/subscriptions/4/edit')
    expect(router.currentRoute.value.path).toBe('/subscriptions/3/edit')
    expect(input().props.value).toBe('draft@example.com')
    expect(dialog()).toBeTruthy()
    const buttons = () => findNodes(dialog()!, node => typeof node.props.onClick === 'function')
    const stay = buttons()[0]!.props.onClick as () => void
    stay()
    await Vue.nextTick()
    expect(dialog()).toBeFalsy()
    expect(input().props.value).toBe('draft@example.com')
    await router.push('/subscriptions/4/edit')
    const discard = buttons().at(-1)!.props.onClick as () => Promise<void>
    await discard()
    await Vue.nextTick()
    expect(router.currentRoute.value.path).toBe('/subscriptions/4/edit')
    expect(input().props.value).toBe('admin4@example.com')
    expect(dialog()).toBeFalsy()
  } finally { app.unmount() }
})
