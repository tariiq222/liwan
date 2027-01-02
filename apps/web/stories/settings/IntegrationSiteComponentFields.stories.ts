import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { ref } from 'vue'
import IntegrationSiteComponentFields from '../../app/components/settings/IntegrationSiteComponentFields.vue'
import { componentDraftOf } from '../../app/utils/integrationSites'
import { storyContext } from '../support/context'
import { companySite, siteComponents } from './integrationFixtures'
import { siteHandlers } from './siteHandlers'

const definition = siteComponents.items[0]!

const meta = {
  title: 'Settings/IntegrationSiteComponentFields', component: IntegrationSiteComponentFields,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/settings/IntegrationSiteComponents.vue:87', 'حقول خدمة واحدة حسب أنواعها، والصفوف كتل متتالية.'), msw: { handlers: { integrations: siteHandlers } } },
  args: { componentKey: definition.key, fields: definition.fields, saved: companySite.components[0]!.values, modelValue: componentDraftOf(definition, companySite.components[0]).values },
  render: args => ({ components: { IntegrationSiteComponentFields }, setup: () => ({ args, value: ref(args.modelValue) }), template: '<div class="max-w-xl"><IntegrationSiteComponentFields v-bind="args" v-model="value" /></div>' }),
} satisfies Meta<typeof IntegrationSiteComponentFields>
export default meta
type Story = StoryObj<typeof meta>

export const Rows: Story = { name: 'صفوف' }
export const Invalid: Story = { name: 'خطأ', args: { errors: { crm_form_ids: 'أكمل كل خانة مطلوبة في الصفوف' } } }
const twoRows = (second: string) => ({ crm_form_ids: [{ name: 'default', intake_id: 4 }, { name: second, intake_id: 5 }] })
export const TwoRows: Story = { name: 'صفان وقاعدة واحدة', args: { modelValue: twoRows('contact') } }
export const RepeatedName: Story = { name: 'اسم مكرر', args: { modelValue: twoRows('default'), errors: { crm_form_ids: 'يوجد صفان بالاسم نفسه. اختر لكل صف اسمًا مختلفًا.' } } }
export const OptionsFailed: Story = {
  name: 'تعذر تحميل الخيارات: تنبيه واحد لكل الصفوف',
  args: { modelValue: twoRows('contact') },
  parameters: { msw: { handlers: { integrations: [http.get('/api/v1/integrations/site-components/:key/options/:path', () => HttpResponse.json({ code: 'server_error', message: 'تعذر التحميل' }, { status: 500 })), ...siteHandlers] } } },
}
export const Disabled: Story = { name: 'معطّل', args: { disabled: true } }
