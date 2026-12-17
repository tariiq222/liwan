import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const component = resolve(__dirname, '../LauncherRow.vue')
const UTooltip = Vue.defineComponent({ props: { text: { type: String, default: '' } }, setup: (_, { slots }) => () => Vue.h('span', slots.default?.()) })
const UButton = Vue.defineComponent({ inheritAttrs: false, props: { to: { type: String, default: '' } }, setup: (props, { attrs, slots }) => () => Vue.h(props.to ? 'a' : 'button', { ...attrs, href: props.to || undefined }, slots.default?.()) })
const card = (extra: Record<string, unknown> = {}) => ({ id: 'projects', labelKey: 'nav.projects', icon: 'i-lucide-folder', to: '/projects', pinnable: true, category: 'team', plan: 'addon', surface: 'indigo', figures: [], ...extra })
const messages = {
  'nav.projects': 'المشاريع',
  'launcher.open': 'فتح التطبيق',
  'launcher.openShort': 'فتح',
  'launcher.pin': 'تثبيت في القائمة الجانبية',
  'launcher.pinShort': 'تثبيت',
  'launcher.unpinShort': 'فك التثبيت',
  'launcher.unpin': 'إزالة من القائمة الجانبية',
  'launcher.alwaysPinned': 'دائمًا في القائمة',
}
const render = (props: Record<string, unknown>) => renderShared(component, props, {}, { messages, stubs: { ...DEFAULT_STUBS, UTooltip, UButton } })

describe('LauncherRow', () => {
  it('makes opening the primary desktop affordance with a directional arrow, keeps a compact single-row mobile card with stretched link and hairline-separated launch chevron, and shows an unclipped 2-line description', async () => {
    const html = await render({ card: card(), description: 'وصف' })
    expect(html).toContain('المشاريع')
    expect(html).toContain('وصف')
    expect(html).toContain('line-clamp-2')
    expect(html).not.toContain('line-clamp-1')
    expect(html).toContain('text-xs leading-4 text-toned')
    expect(html).toContain('sm:text-[0.8125rem] sm:leading-5')
    expect(html).toContain('flex min-w-0 items-center gap-2.5 rounded-card bg-default px-3 py-2.5')
    expect(html).toContain('href="/projects"')
    expect(html).toContain('after:absolute after:inset-0')
    expect(html).toContain('relative z-10')
    expect(html).toMatch(/size="sm"[^>]*color="neutral"[^>]*variant="outline"[^>]*trailing-icon="i-lucide-arrow-left"[^>]*static after:absolute after:inset-0[^>]*data-testid="launcher-open"[^>]*aria-label="فتح التطبيق: المشاريع"[^>]*>فتح</)
    expect(html).toMatch(/<span[^>]*flex self-stretch items-center border-s border-default ps-2\.5 ms-0\.5 sm:hidden[^>]*aria-hidden="true"[^>]*><span[^>]*name="i-lucide-chevron-left"[^>]*ltr:rotate-180[^>]*data-testid="launcher-mobile-chevron"/)
  })

  it('draws the application icon as a compact identity tile scoped by its id', async () => {
    const html = await render({ card: card() })
    expect(html).toContain('data-app="projects"')
    expect(html).toContain('liwan-app-tile')
    expect(html).toContain('size-9')
    expect(html).toContain('sm:size-10')
  })

  it('renders a quiet ghost pin/unpin corner button on desktop with a comfortable bordered mobile pill and disables until hydrated', async () => {
    const free = await render({ card: card() })
    expect(free).toContain('aria-label="تثبيت في القائمة الجانبية: المشاريع"')
    expect(free).toMatch(/aria-pressed="false"/)
    expect(free).toMatch(/size="sm"[^>]*color="neutral"[^>]*variant="ghost"[^>]*icon="i-lucide-pin"[^>]*liwan-touch-target[^>]*max-md:min-w-11[^>]*text-muted hover:text-highlighted[^>]*data-testid="launcher-pin"[^>]*>\s*تثبيت\s*</)
    expect(free).not.toContain('i-lucide-pin-off')
    expect(free).not.toContain('min-h-[40px]')

    const pinned = await render({ card: card(), pinned: true })
    expect(pinned).toContain('aria-label="إزالة من القائمة الجانبية: المشاريع"')
    expect(pinned).toMatch(/aria-pressed="true"/)
    expect(pinned).toMatch(/size="sm"[^>]*color="neutral"[^>]*variant="soft"[^>]*icon="i-lucide-pin"[^>]*text-primary[^>]*data-testid="launcher-pin"[^>]*>\s*فك التثبيت\s*</)
    expect(pinned).not.toContain('i-lucide-pin-off')
    expect(pinned).not.toContain('إلغاء التثبيت')
    expect(pinned).not.toContain('مثبّت')
    expect(await render({ card: card(), pinPending: true })).toContain('disabled')
  })

  it('shows plain muted always-in-sidebar text and mobile launch chevron instead of a badge or pin button for core apps', async () => {
    const html = await render({ card: card({ pinnable: false }) })
    expect(html).not.toContain('launcher-pin')
    expect(html).toContain('data-testid="launcher-always-pinned"')
    expect(html).toMatch(/<span[^>]*text-xs text-muted[^>]*data-testid="launcher-always-pinned"/)
    expect(html).toContain('دائمًا في القائمة')
    expect(html).toContain('data-testid="launcher-mobile-chevron"')
  })
})
