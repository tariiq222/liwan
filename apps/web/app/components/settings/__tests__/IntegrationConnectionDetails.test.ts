import { resolve } from 'node:path'
import type { IntegrationConnectionUpdate } from '@liwan/contracts'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import * as integrationConnections from '../../../utils/integrationConnections'
import * as integrationLabels from '../../../utils/integrationLabels'
import * as integrationGuide from '../../../utils/integrationGuide'
import * as integrationStateBadge from '../../../utils/integrationStateBadge'
import { meta, providers } from '../../../../stories/settings/integrationFixtures'

const passthrough = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, slots.default?.()) } })

async function mount() {
  const mutateAsync = vi.fn(async ({ body }: { id: number; body: IntegrationConnectionUpdate }) => ({ ...meta, ...body }))
  const mutation = () => ({ isPending: Vue.ref(false), mutateAsync })
  const component = loadShared(resolve(import.meta.dirname, '../IntegrationConnectionDetails.vue'), {
    globals: { reactive: Vue.reactive, useToast: () => ({ add: vi.fn() }), useClipboard: () => ({ copy: vi.fn() }) },
    modules: {
      '@liwan/ui/app/utils/formatDate': { formatDateTime: (value: string) => value },
      '@liwan/ui/app/utils/statusBadge': { badgeLabel: () => 'Connected' },
      '@/composables/useApi': { ApiError },
      '@/composables/useIntegrationConnections': { useDeleteIntegrationConnection: mutation, useRotateIntegrationSecret: mutation, useTestIntegrationConnection: mutation, useUpdateIntegrationConnection: mutation },
      '@/composables/useIntegrationProviders': { useStartIntegrationOAuth: mutation },
      '@/utils/integrationConnections': integrationConnections,
      '@/utils/integrationGuide': integrationGuide,
      '@/utils/integrationLabels': integrationLabels,
      '@/utils/integrationStateBadge': integrationStateBadge,
    },
  })
  const app = hostRenderer.createApp(component, { connection: meta, provider: providers.items[0], canManage: true })
  for (const [name, stub] of Object.entries({ ...DEFAULT_STUBS, ...Object.fromEntries(['SharedUnsavedChanges', 'SharedRecordSection', 'SharedSettingRow', 'SharedStatusBadge', 'SharedInlineConfirm', 'SettingsIntegrationProviderGuide', 'UFormField', 'UInput'].map(name => [name, passthrough])) })) app.component(name, stub)
  const root = createHostNode()
  app.mount(root)
  await Vue.nextTick()
  const node = (testId: string) => findNode(root, candidate => candidate.props['data-testid'] === testId)!
  return { app, node, mutateAsync }
}

describe('IntegrationConnectionDetails optional app id', () => {
  it('keeps a cleared app id dirty and sends null on save', async () => {
    const page = await mount()
    ;(page.node('integration-app-id').props['onUpdate:modelValue'] as (value: string) => void)(' ')
    await Vue.nextTick()
    expect(page.node('integration-save-identity').props.disabled).toBe(false)
    await (page.node('integration-save-identity').props.onClick as () => Promise<void>)()
    expect(page.mutateAsync).toHaveBeenCalledWith({ id: meta.id, body: { label: meta.label, app_id: null } })
    page.app.unmount()
  })
})
