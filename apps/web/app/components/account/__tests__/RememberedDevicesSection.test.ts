import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../RememberedDevicesSection.vue')
const passthrough = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })

function renderSection(items: Array<{ id: number; label: string; issued_at: string | null; expires_at: string | null; last_used_at: string | null }>) {
  return renderShared(file, {}, {}, {
    stubs: {
      ...DEFAULT_STUBS,
      SharedFormSection: passthrough,
      SharedPageState: passthrough,
      SharedEmptyState: Vue.defineComponent({ inheritAttrs: false, props: ['title'], setup: (p, { attrs }) => () => Vue.h('div', attrs, p.title) }),
      SharedInlineConfirm: passthrough,
    },
    globals: {
      useToast: () => ({ add: vi.fn() }),
      useHydrated: () => Vue.ref(true),
    },
    modules: {
      '@liwan/ui/app/utils/formatDate': { formatDate: (v: string) => v },
      './rememberedDevices': {
        useRememberedDevices: () => ({ data: Vue.ref({ items, total: items.length }), error: Vue.ref(null), isPending: Vue.ref(false), refetch: vi.fn() }),
        useForgetDevices: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false), reset: vi.fn() }),
      },
    },
  })
}

describe('RememberedDevicesSection', () => {
  it('shows SharedEmptyState and hides the destructive revoke button when there are no devices', async () => {
    const html = await renderSection([])
    expect(html).toContain('data-testid="account-devices-empty"')
    expect(html).not.toContain('data-testid="account-devices-forget"')
  })

  it('lists remembered devices and offers revoking other devices when non-empty', async () => {
    const html = await renderSection([{ id: 1, label: 'Safari · macOS', issued_at: '2026-11-01', expires_at: null, last_used_at: '2026-12-01' }])
    expect(html).toContain('data-testid="account-device"')
    expect(html).toContain('Safari · macOS')
    expect(html).toContain('data-testid="account-devices-forget"')
    expect(html).not.toContain('data-testid="account-devices-empty"')
  })
})
