import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import IntegrationSiteComponentFields from '../../app/components/settings/IntegrationSiteComponentFields.vue'
import { componentDraftOf } from '../../app/utils/integrationSites'
import { storyContext } from '../support/context'
import { companySite, siteComponents } from './integrationFixtures'
import { siteHandlers } from './siteHandlers'

const definition = siteComponents.items[0]!

const meta = {
  title: 'Settings/IntegrationSiteComponentFields', component: IntegrationSiteComponentFields,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/settings/IntegrationSiteComponents.vue:86', 'حقول خدمة واحدة حسب أنواعها، والصفوف كتل متتالية.'), msw: { handlers: { integrations: siteHandlers } } },
  args: { componentKey: definition.key, fields: definition.fields, saved: companySite.components[0]!.values, modelValue: componentDraftOf(definition, companySite.components[0]).values },
  render: args => ({ components: { IntegrationSiteComponentFields }, setup: () => ({ args, value: ref(args.modelValue) }), template: '<div class="max-w-xl"><IntegrationSiteComponentFields v-bind="args" v-model="value" /></div>' }),
} satisfies Meta<typeof IntegrationSiteComponentFields>
export default meta
type Story = StoryObj<typeof meta>

export const Rows: Story = { name: 'صفوف' }
export const Invalid: Story = { name: 'خطأ', args: { errors: { crm_form_ids: 'أكمل كل خانة مطلوبة في الصفوف' } } }
export const Disabled: Story = { name: 'معطّل', args: { disabled: true } }
