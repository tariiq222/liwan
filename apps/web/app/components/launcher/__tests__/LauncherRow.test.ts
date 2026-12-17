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
  'launcher.pin': 'تثبيت في الشريط',
  'launcher.pinShort': 'تثبيت',
  'launcher.pinnedShort': 'مثبّت',
  'launcher.unpinShort': 'إلغاء التثبيت',
  'launcher.unpin': 'إزالة من الشريط',
  'launcher.alwaysPinned': 'دائمًا في القائمة',
}
const render = (props: Record<string, unknown>) => renderShared(component, props, {}, { messages, stubs: { ...DEFAULT_STUBS, UTooltip, UButton } })

describe('LauncherRow', () => {
  it('stretches the title link across the card, renders a size-sm desktop open button, a mobile launch chevron, and clamps the description responsively', async () => {
    const html = await render({ card: card(), description: 'وصف' })
    expect(html).toContain('المشاريع')
    expect(html).toContain('وصف')
    expect(html).toContain('line-clamp-1')
    expect(html).toContain('sm:line-clamp-2')
    expect(html).toContain('href="/projects"')
    expect(html).toContain('after:absolute after:inset-0')
    expect(html).toContain('relative z-10')
    expect(html).toMatch(/size="sm"[^>]*color="neutral"[^>]*variant="outline"[^>]*class="relative z-10 hidden sm:inline-flex"[^>]*data-testid="launcher-open"[^>]*aria-label="فتح التطبيق: المشاريع"[^>]*>فتح</)
    expect(html).toMatch(/name="i-lucide-chevron-left"[^>]*ltr:rotate-180 sm:hidden[^>]*data-testid="launcher-mobile-chevron"/)
  })

  it('draws the application icon as a compact identity tile scoped by its id', async () => {
    const html = await render({ card: card() })
    expect(html).toContain('data-app="projects"')
    expect(html).toContain('liwan-app-tile')
    expect(html).toContain('size-10')
  })

  it('has a size-sm labelled pin toggle on both mobile and desktop distinguishing pinned vs unpinned, and disables until hydrated', async () => {
    const free = await render({ card: card() })
    expect(free).toContain('aria-label="تثبيت في الشريط: المشاريع"')
    expect(free).toMatch(/aria-pressed="false"/)
    expect(free).toContain('size="sm"')
    expect(free).toContain('min-h-10')
    expect(free).toContain('icon="i-lucide-pin"')
    expect(free).toContain('color="neutral"')
    expect(free).toContain('variant="outline"')
    expect(free).toMatch(/data-testid="launcher-pin"[^>]*><span>تثبيت<\/span>/)

    const pinned = await render({ card: card(), pinned: true })
    expect(pinned).toContain('aria-label="إزالة من الشريط: المشاريع"')
    expect(pinned).toMatch(/aria-pressed="true"/)
    expect(pinned).toContain('size="sm"')
    expect(pinned).toContain('icon="i-lucide-pin-off"')
    expect(pinned).toContain('color="primary"')
    expect(pinned).toContain('variant="soft"')
    expect(pinned).toContain('ring-primary/30')
    expect(pinned).toMatch(/data-testid="launcher-pin"[^>]*>(?:<!--\[-->)?<span class="sm:hidden">مثبّت<\/span><span class="hidden sm:inline">إلغاء التثبيت<\/span>/)
    expect(await render({ card: card(), pinPending: true })).toContain('disabled')
  })

  it('shows plain muted always-in-sidebar text with a pin icon and mobile launch chevron instead of a badge or pin button for core apps', async () => {
    const html = await render({ card: card({ pinnable: false }) })
    expect(html).not.toContain('launcher-pin')
    expect(html).toContain('data-testid="launcher-always-pinned"')
    expect(html).toMatch(/<span[^>]*text-muted[^>]*data-testid="launcher-always-pinned"/)
    expect(html).toContain('name="i-lucide-pin"')
    expect(html).toContain('دائمًا في القائمة')
    expect(html).toContain('data-testid="launcher-mobile-chevron"')
  })
})
