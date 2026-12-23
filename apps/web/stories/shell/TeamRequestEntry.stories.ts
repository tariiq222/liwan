import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import TeamRequestEntry from '../../app/components/shell/TeamRequestEntry.vue'
import { shellMe } from '../fixtures/shell'
import { feedbackAccepted, feedbackConfig, feedbackRefused } from '../handlers/feedback'
import { storyContext } from '../support/context'

/** A root-company manager with a desk to send to. */
const manager = http.get('/api/v1/me', () => HttpResponse.json(shellMe))

const meta = {
  title: 'Shell/TeamRequestEntry',
  component: TeamRequestEntry,
  parameters: {
    layout: 'padded',
    msw: { handlers: { api: [manager, feedbackConfig(true), feedbackAccepted] } },
    ...storyContext('apps/web/app/pages/subscription/index.vue:197', 'طلب إلى فريق ليوان من مكانه: زر واحد يفتح النموذج في الموضع نفسه. يظهر في صفحة الاشتراك (تغيير أو إلغاء) وفي صفحة التطبيق المقفل (طلب تجربة).'),
  },
  args: { kinds: ['subscription_change', 'subscription_cancel'] },
} satisfies Meta<typeof TeamRequestEntry>
export default meta
type Story = StoryObj<typeof meta>

async function openForm(canvasElement: HTMLElement) {
  const canvas = within(canvasElement)
  const button = await canvas.findByTestId('team-request-open')
  await waitFor(() => expect(button).toBeEnabled())
  await userEvent.click(button)
  return canvas
}

async function fillAndSend(canvasElement: HTMLElement) {
  const canvas = await openForm(canvasElement)
  await userEvent.type(await canvas.findByTestId('team-request-body'), 'نحتاج إضافة خمسة مستخدمين.')
  await userEvent.click(canvas.getByTestId('team-request-submit'))
  return canvas
}

export const Collapsed: Story = { name: 'مطوي: زر واحد' }

export const Open: Story = {
  name: 'النموذج مفتوح: تغيير أو إلغاء',
  play: async ({ canvasElement }) => { await openForm(canvasElement) },
}

export const Trial: Story = {
  name: 'طلب تجربة تطبيق',
  args: { kinds: ['app_trial'], application: 'إدارة العملاء' },
  play: async ({ canvasElement }) => { await openForm(canvasElement) },
}

export const TrialWithoutApplication: Story = {
  name: 'طلب تجربة دون تطبيق محدد: التفاصيل مطلوبة',
  args: { kinds: ['app_trial'] },
  play: async ({ canvasElement }) => { await openForm(canvasElement) },
}

export const Sent: Story = {
  name: 'بعد الإرسال: رقم الطلب والمتابعة',
  play: async ({ canvasElement }) => {
    const canvas = await fillAndSend(canvasElement)
    await expect(await canvas.findByTestId('feedback-ticket')).toHaveTextContent('TCK-00418')
  },
}

export const Unavailable: Story = {
  name: 'تعذّر الإرسال: رسالة واحدة',
  parameters: { msw: { handlers: { api: [manager, feedbackConfig(true), feedbackRefused(502, 'feedback_unavailable')] } } },
  play: async ({ canvasElement }) => {
    const canvas = await fillAndSend(canvasElement)
    await expect(await canvas.findByTestId('team-request-error')).toBeVisible()
  },
}
