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
  'launcher.pinned': 'مثبّت',
  'launcher.unpin': 'إزالة من الشريط',
  'launcher.alwaysPinned': 'دائمًا في القائمة',
}
const render = (props: Record<string, unknown>) => renderShared(component, props, {}, { messages, stubs: { ...DEFAULT_STUBS, UTooltip, UButton } })

describe('LauncherRow', () => {
  it('opens the app with a short button whose name still says what it opens, and describes it', async () => {
    const html = await render({ card: card(), description: 'وصف' })
    expect(html).toContain('>المشاريع</h3>')
    expect(html).toContain('>وصف</p>')
    expect(html).toMatch(/aria-label="فتح التطبيق: المشاريع"[^>]*>فتح</)
    expect(html).toContain('href="/projects"')
    expect(html).toContain('after:absolute after:inset-0')
    expect(html).toContain('relative z-10')
  })

  it('draws the application icon as an identity tile scoped by its id', async () => {
    const html = await render({ card: card() })
    expect(html).toContain('data-app="projects"')
    expect(html).toContain('liwan-app-tile')
  })

  it('has a labelled pin button that distinguishes pinned vs unpinned, and is disabled until the page is ready', async () => {
    const free = await render({ card: card() })
    expect(free).toContain('aria-label="تثبيت في الشريط: المشاريع"')
    expect(free).toMatch(/aria-pressed="false"/)
    expect(free).toMatch(/data-testid="launcher-pin"[^>]*>تثبيت</)
    expect(free).toContain('color="neutral"')
    expect(free).toContain('variant="outline"')
    const pinned = await render({ card: card(), pinned: true })
    expect(pinned).toContain('aria-label="إزالة من الشريط: المشاريع"')
    expect(pinned).toMatch(/aria-pressed="true"/)
    expect(pinned).toMatch(/data-testid="launcher-pin"[^>]*>مثبّت</)
    expect(pinned).toContain('color="primary"')
    expect(pinned).toContain('variant="soft"')
    expect(await render({ card: card(), pinPending: true })).toContain('disabled')
  })

  it('shows an always-in-sidebar badge and no pin button for an application the sidebar always shows', async () => {
    const html = await render({ card: card({ pinnable: false }) })
    expect(html).not.toContain('launcher-pin')
    expect(html).toContain('data-testid="launcher-always-pinned"')
    expect(html).toContain('دائمًا في القائمة')
  })
})
