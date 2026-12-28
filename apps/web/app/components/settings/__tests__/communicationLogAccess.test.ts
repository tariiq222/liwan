import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import * as endpointLabels from '../../../utils/integrationEndpoints'
import * as integrationLabels from '../../../utils/integrationLabels'
import * as messageLabels from '../../../utils/integrationMessaging'
import * as voiceLabels from '../../../utils/integrationVoice'

const list = () => ({ data: Vue.ref({ items: [], total: 0 }), isLoading: Vue.ref(false), isFetching: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() })

/** Whether the log card, set up for a reader with these capabilities, asks for the list that needs `integrations.read`. */
function readsConfiguration(file: string, capabilities: string[]): boolean {
  const filename = new URL(`../${file}`, import.meta.url).pathname
  const source = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: file }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  let enabled: Vue.MaybeRefOrGetter<boolean> = true
  const bindings = {
    _defineComponent: Vue.defineComponent, computed: Vue.computed, reactive: Vue.reactive, ref: Vue.ref, watch: Vue.watch,
    useId: () => 'log', refDebounced: (value: unknown) => value, formatDateTime: () => '',
    useI18n: () => ({ t: (key: string) => key, te: () => true }), useHydrated: () => Vue.ref(true), useToast: () => ({ add: vi.fn() }),
    useAccess: () => ({ can: (key: string) => capabilities.includes(key) }),
    ...endpointLabels, ...integrationLabels, ...messageLabels, ...voiceLabels,
    CommunicationMessageStatus: {}, CommunicationCallStatus: {}, COMMUNICATION_PAGE_SIZE: 20, DELIVERY_PAGE_SIZE: 20,
    useIntegrationMessages: list, useIntegrationCalls: list, useIntegrationDeliveries: list,
    useRetryMessage: () => ({ isPending: Vue.ref(false) }), useRedeliverIntegrationDelivery: () => ({ isPending: Vue.ref(false) }),
    useIntegrationSenderOptions: (_filters: unknown, gate: Vue.MaybeRefOrGetter<boolean> = true) => { enabled = gate; return list() },
    useIntegrationEndpoints: (gate: Vue.MaybeRefOrGetter<boolean> = true) => { enabled = gate; return list() },
  }
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const scope = Vue.effectScope()
  scope.run(() => component.setup({ canRetry: false, canRedeliver: false }, { expose: () => {}, emit: () => {} }))
  const reads = Vue.toValue(enabled)
  scope.stop()
  return reads
}

describe('log cards for a reader without integrations.read', () => {
  it.each(['CommunicationLogCard.vue', 'CommunicationCallLogCard.vue', 'IntegrationDeliveriesCard.vue'])('%s reads the senders or endpoints only with integrations.read', (file) => {
    expect(readsConfiguration(file, ['integrations.log.read'])).toBe(false)
    expect(readsConfiguration(file, ['integrations.log.read', 'integrations.read'])).toBe(true)
  })
})
