import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '../../../packages/ui/test/helpers/renderShared'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import * as navigation from '../app/utils/supportNavigation'
import ar from '../i18n/locales/ar/platformCenterSupport.json'
import en from '../i18n/locales/en/platformCenterSupport.json'

const workspace = { id: '11111111-2222-4333-8444-555555555555', status: 'active', commercial_mode: 'saas', hosting_model: 'shared_managed', operations_enabled: true }
const Button = Vue.defineComponent({
  props: ['to', 'label', 'disabled'],
  setup: props => () => props.to
    ? Vue.h('a', { href: `${props.to.path}?${new URLSearchParams(props.to.query)}` }, props.label)
    : Vue.h('button', { disabled: props.disabled }, props.label),
})
const messages = (locale: 'ar' | 'en') => {
  const value = (locale === 'ar' ? ar : en).platformCenterSupport
  return { 'platformCenterSupport.openVisit': value.openVisit, 'platformCenterSupport.navigation.permission': value.navigation.permission, 'platformCenterSupport.navigation.unavailable': value.navigation.unavailable }
}
function render(locale: 'ar' | 'en', current = true, grants = ['platform_center.workspaces.read', 'platform_center.workspaces.support.enter'], route = '/platform-center/customers/7?returnTo=%2Fplatform-center%2Fcustomers%3Fq%3DAli') {
  return renderShared(resolve(import.meta.dirname, '../app/components/platform-center/support/SupportVisitAction.vue'), { workspace, current }, {}, {
    globals: { useAccess: () => ({ can: (key: string) => grants.includes(key) }), useRoute: () => ({ fullPath: route }) },
    modules: {
      '../../../../i18n/locales/ar/platformCenterSupport.json': { default: ar }, '../../../../i18n/locales/en/platformCenterSupport.json': { default: en },
      '@liwan/ui/app/utils/safeReturnTo': { safeReturnTo }, '../../../utils/supportNavigation': navigation,
    }, messages: messages(locale), stubs: { UButton: Button },
  })
}
describe.each(['ar', 'en'] as const)('support action in %s', locale => {
  it('renders an SSR-safe local link preserving the customer journey', async () => {
    const html = await render(locale)
    expect(html).toContain('/platform-center/workspaces/support/11111111-2222-4333-8444-555555555555?returnTo=%2Fplatform-center%2Fcustomers%2F7')
    expect(html).toContain(messages(locale)['platformCenterSupport.openVisit'])
    expect(html).not.toContain('role="status"')
  })
  it('shows missing permission separately from unavailable current workspace evidence', async () => {
    const denied = await render(locale, true, ['platform_center.workspaces.read'])
    const unavailable = await render(locale, false)
    expect(denied).toContain(messages(locale)['platformCenterSupport.navigation.permission'])
    expect(unavailable).toContain(messages(locale)['platformCenterSupport.navigation.unavailable'])
    for (const html of [denied, unavailable]) { expect(html).toContain('<button disabled'); expect(html).not.toContain('href=') }
  })
  it('keeps an unsafe return address local', async () => {
    const html = await render(locale, true, undefined, '//evil.example/file')
    expect(html).toContain('returnTo=%2Fplatform-center%2Fworkspaces')
    expect(html).not.toContain('evil.example')
  })
})
