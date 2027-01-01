import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import CrmIntakeSitesCard from '../../../app/components/crm/settings/CrmIntakeSitesCard.vue'
import { storyContext } from '../../support/context'
import { crmSettingsAccess, crmSettingsOnly, crmWithoutSites, intakeSites, pausedIntakeSites, webFormIntake } from './crmIntakeFixtures'

const list = (body: unknown, status = 200) => http.get('/api/v1/integrations/sites', () => HttpResponse.json(body as Record<string, unknown>, { status }))
const serve = (...handlers: ReturnType<typeof http.get>[]) => ({ msw: { handlers: { api: handlers } } })

const meta = {
  title: 'CRM/CrmIntakeSitesCard',
  component: CrmIntakeSitesCard,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/settings/apps/crm/intakes/[id]/edit.vue:42', 'المواقع التي ترسل نماذجها إلى قناة نموذج الموقع: اسم الموقع والنموذج ورابط صفحة الموقع، وحالة فارغة بزر إضافة موقع.'),
    ...serve(crmSettingsAccess(), list(intakeSites)),
  },
  args: { intake: webFormIntake },
  render: args => ({ components: { CrmIntakeSitesCard }, setup: () => ({ args }), template: '<div class="max-w-2xl"><CrmIntakeSitesCard v-bind="args" /></div>' }),
} satisfies Meta<typeof CrmIntakeSitesCard>
export default meta
type Story = StoryObj<typeof meta>

export const Forms: Story = { name: 'نماذج ترسل هنا' }
export const Stopped: Story = { name: 'لا ترسل الآن: موقع موقوف ونموذج متوقف', parameters: serve(crmSettingsAccess(), list(pausedIntakeSites)) }
export const Empty: Story = { name: 'لا موقع يرسل', parameters: serve(crmSettingsAccess(), list({ items: [], total: 0 })) }
export const ReadingOnly: Story = { name: 'فارغة بلا صلاحية إضافة', parameters: serve(crmSettingsAccess(false), list({ items: [], total: 0 })) }
export const Failed: Story = { name: 'تعذر التحميل', parameters: serve(crmSettingsAccess(), list({ code: 'server_error', message: 'تعذر التحميل' }, 500)) }
export const NoReadAccess: Story = { name: 'بلا صلاحية التكاملات', parameters: serve(crmSettingsOnly, list(intakeSites)) }
export const SitesOff: Story = { name: 'المواقع خارج الباقة: لا بطاقة', parameters: serve(crmWithoutSites, list(intakeSites)) }
