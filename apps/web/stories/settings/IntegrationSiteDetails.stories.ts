import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import IntegrationSiteDetails from '../../app/components/settings/IntegrationSiteDetails.vue'
import { storyContext } from '../support/context'
import { companySite, pausedSite, SITE_KEY_VALUE } from './integrationFixtures'
import { siteHandlers } from './siteHandlers'

const base = '/api/v1/integrations/sites/7'
const handlers = (...first: ReturnType<typeof http.get>[]) => ({
  msw: { handlers: { integrations: [
    ...first,
    http.patch(base, () => HttpResponse.json(companySite)),
    http.put(`${base}/components/:key`, () => HttpResponse.json(companySite)),
    http.post(`${base}/rotate`, () => HttpResponse.json({ site: companySite, value: SITE_KEY_VALUE })),
    http.delete(base, () => new HttpResponse(null, { status: 204 })),
    ...siteHandlers,
  ] } },
})

const meta = {
  title: 'Settings/IntegrationSiteDetails', component: IntegrationSiteDetails,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/integrations/sites/[id].vue:40', 'صفحة الموقع: الحالة وإجراءاتها، والإعدادات، وما يستطيع فعله، وبيانات الربط.') },
  args: { site: companySite, canManage: true },
  render: args => ({ components: { IntegrationSiteDetails }, setup: () => ({ args }), template: '<div class="max-w-2xl"><IntegrationSiteDetails v-bind="args" /></div>' }),
} satisfies Meta<typeof IntegrationSiteDetails>
export default meta
type Story = StoryObj<typeof meta>

export const Active: Story = { name: 'موقع مفعّل', parameters: handlers() }
export const SwitchedOff: Story = { name: 'موقوف بلا حساب تحقق', args: { site: pausedSite }, parameters: handlers() }
export const ReadOnly: Story = { name: 'عرض فقط', args: { canManage: false }, parameters: handlers() }
export const KeptForReading: Story = { name: 'الميزة متوقفة: عرض فقط بسببه', args: { canManage: false, keptForReading: true }, parameters: handlers() }

/** Changes the name and saves it. */
async function rename(canvasElement: HTMLElement) {
  const canvas = within(canvasElement)
  const name = await canvas.findByTestId('integration-site-name')
  await waitFor(() => expect(name).toBeEnabled())
  await userEvent.type(name, ' الجديد')
  await userEvent.click(canvas.getByTestId('integration-site-save'))
  return canvas
}

export const Conflict: Story = {
  name: 'تغيّر من مكان آخر',
  parameters: handlers(http.patch(base, () => HttpResponse.json({ code: 'conflict', message: 'stale' }, { status: 409 }))),
  play: async ({ canvasElement }) => {
    const canvas = await rename(canvasElement)
    await expect(await canvas.findByTestId('integration-site-conflict')).toBeVisible()
    await expect(canvas.getByTestId('integration-site-name')).toHaveValue('موقع الشركة الجديد')
  },
}
export const CurrentValuesNotLoaded: Story = {
  name: 'تغيّر من مكان آخر وتعذر التحميل',
  parameters: Conflict.parameters,
  play: async ({ canvasElement }) => {
    const canvas = await rename(canvasElement)
    await userEvent.click(await canvas.findByTestId('integration-site-reload'))
    await expect(await canvas.findByTestId('integration-site-error')).toBeVisible()
    await expect(canvas.getByTestId('integration-site-name')).toHaveValue('موقع الشركة الجديد')
  },
}
export const SaveRefused: Story = {
  name: 'رُفض الحفظ',
  parameters: handlers(http.patch(base, () => HttpResponse.json({ code: 'forbidden', message: 'forbidden' }, { status: 403 }))),
  play: async ({ canvasElement }) => {
    const canvas = await rename(canvasElement)
    await expect(await canvas.findByTestId('integration-site-error')).toBeVisible()
  },
}
export const VisitorCheckMissing: Story = {
  name: 'خدمة تحتاج حساب تحقق',
  args: { site: { ...companySite, human_check_connection: null } },
  parameters: handlers(),
  play: async ({ canvasElement }) => {
    const save = await within(canvasElement).findByTestId('integration-site-component-save-crm.lead_form')
    await waitFor(() => expect(save).toBeEnabled())
    await userEvent.click(save)
    await waitFor(() => expect(within(canvasElement).getByTestId('integration-site-connection')).toHaveFocus())
  },
}
