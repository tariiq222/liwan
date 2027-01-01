import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import IntegrationSiteDetails from '../../app/components/settings/IntegrationSiteDetails.vue'
import { storyContext } from '../support/context'
import { companySite, pausedSite, SITE_KEY_VALUE } from './integrationFixtures'
import { siteHandlers } from './siteHandlers'

const base = '/api/v1/integrations/sites/7'
const handlers = () => ({
  msw: { handlers: { integrations: [
    http.patch(base, () => HttpResponse.json(companySite)),
    http.put(`${base}/components/:key`, () => HttpResponse.json(companySite)),
    http.post(`${base}/rotate`, () => HttpResponse.json({ site: companySite, value: SITE_KEY_VALUE })),
    http.delete(base, () => new HttpResponse(null, { status: 204 })),
    ...siteHandlers,
  ] } },
})

const meta = {
  title: 'Settings/IntegrationSiteDetails', component: IntegrationSiteDetails,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/integrations/sites/[id].vue:35', 'صفحة الموقع: الحالة وإجراءاتها، والإعدادات، وما يستطيع فعله، وبيانات الربط.') },
  args: { site: companySite, canManage: true },
  render: args => ({ components: { IntegrationSiteDetails }, setup: () => ({ args }), template: '<div class="max-w-2xl"><IntegrationSiteDetails v-bind="args" /></div>' }),
} satisfies Meta<typeof IntegrationSiteDetails>
export default meta
type Story = StoryObj<typeof meta>

export const Active: Story = { name: 'موقع مفعّل', parameters: handlers() }
export const SwitchedOff: Story = { name: 'موقوف بلا حساب تحقق', args: { site: pausedSite }, parameters: handlers() }
export const ReadOnly: Story = { name: 'عرض فقط', args: { canManage: false }, parameters: handlers() }
