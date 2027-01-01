import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import IntegrationSiteSettingsFields from '../../app/components/settings/IntegrationSiteSettingsFields.vue'
import { siteDraftOf } from '../../app/utils/integrationSites'
import { storyContext } from '../support/context'
import { companySite } from './integrationFixtures'
import { siteHandlers } from './siteHandlers'

const meta = {
  title: 'Settings/IntegrationSiteSettingsFields', component: IntegrationSiteSettingsFields,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/settings/IntegrationSiteForm.vue:66', 'حقول إعدادات الموقع المشتركة بين الإنشاء والصفحة.'), msw: { handlers: { integrations: siteHandlers } } },
  args: { errors: {}, idPrefix: 'story-site', current: companySite.human_check_connection, modelValue: siteDraftOf(companySite) },
  render: args => ({ components: { IntegrationSiteSettingsFields }, setup: () => ({ args, value: ref(args.modelValue) }), template: '<div class="max-w-xl"><IntegrationSiteSettingsFields v-bind="args" v-model="value" /></div>' }),
} satisfies Meta<typeof IntegrationSiteSettingsFields>
export default meta
type Story = StoryObj<typeof meta>

export const Filled: Story = { name: 'معبّأة' }
export const Errors: Story = { name: 'أخطاء', args: { errors: { allowed_origins: 'أضف عنوانًا واحدًا على الأقل' } } }
export const Disabled: Story = { name: 'معطّلة', args: { disabled: true } }
export const UnnamedAccount: Story = { name: 'حساب تحقق بلا اسم، عرض فقط', args: { disabled: true, current: { id: 5, label: '', site_key: '0x4AAAAAAAexample' } } }
