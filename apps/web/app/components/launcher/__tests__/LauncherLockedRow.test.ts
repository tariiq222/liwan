import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as subscriptionUtils from '../../../utils/subscription'

const component = resolve(__dirname, '../LauncherLockedRow.vue')
const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: String, default: '' }, disabled: Boolean },
  setup: (props, { attrs, slots }) => () => Vue.h(props.to ? 'a' : 'button', { ...attrs, href: props.to || undefined, disabled: props.disabled || undefined }, slots.default?.()),
})
const messages: Record<string, string> = {
  'nav.hr': 'الموارد البشرية', 'launcher.apps.hr.description': 'شؤون الموظفين والرواتب.',
  'launcher.locked.request': 'اطلب تفعيله', 'launcher.locked.requestLabel': 'اطلب تفعيل التطبيق', 'launcher.locked.ask': 'اطلب من مسؤول الاشتراك.',
}
const app = { appId: 'hr', labelKey: 'nav.hr', icon: 'i-lucide-users' }
const render = (props: Record<string, unknown>) => renderShared(component, { app, ...props }, {}, {
  messages, stubs: { ...DEFAULT_STUBS, UButton },
  globals: { useI18n: () => ({ t: (key: string) => messages[key] ?? key, te: (key: string) => key in messages, locale: Vue.ref('ar') }) },
  modules: { '@/utils/subscription': subscriptionUtils },
})

describe('LauncherLockedRow', () => {
  it('shows the application with a request link that names it, and no price', async () => {
    const html = await render({ canRequest: true })
    expect(html).toContain('data-testid="launcher-locked-row"'); expect(html).toContain('data-app="hr"')
    expect(html).toContain('>الموارد البشرية</h3>'); expect(html).toContain('شؤون الموظفين والرواتب.')
    expect(html).toContain('href="/subscription/requests/new?app=hr"'); expect(html).toContain('aria-label="اطلب تفعيل التطبيق: الموارد البشرية"')
    expect(html).not.toMatch(/ر\.س|SAR|launcher-addon-price|subscription\/change/)
  })

  it('tells a reader who may not manage the subscription who to ask, instead of a dead button', async () => {
    const html = await render({ canRequest: false })
    expect(html).toContain('data-testid="launcher-locked-ask"'); expect(html).not.toContain('launcher-locked-request'); expect(html).not.toContain('href=')
  })

  it('disables the request before the page is hydrated', async () => {
    expect(await render({ canRequest: true, actionPending: true })).toMatch(/<a[^>]*disabled/)
  })
})
