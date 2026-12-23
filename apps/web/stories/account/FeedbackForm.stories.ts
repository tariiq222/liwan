import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import FeedbackForm from '../../app/components/account/FeedbackForm.vue'
import { feedbackAccepted, feedbackConfig, feedbackRefused } from '../handlers/feedback'
import { storyContext } from '../support/context'

const meta = {
  title: 'Account/FeedbackForm',
  component: FeedbackForm,
  parameters: {
    layout: 'padded',
    msw: { handlers: { api: [feedbackConfig(true), feedbackAccepted] } },
    ...storyContext('apps/web/app/pages/account/feedback.vue:16', 'نموذج ملاحظة أو مشكلة إلى فريق المنتج: النوع والعنوان والتفاصيل بعدّاد، والإرسال معطّل حتى يكتمل. بعد الإرسال يحلّ الرد محل النموذج: رقم الطلب ورابط المتابعة ونص «ماذا بعد؟».'),
  },
} satisfies Meta<typeof FeedbackForm>
export default meta
type Story = StoryObj<typeof meta>

async function fillAndSend(canvasElement: HTMLElement) {
  const canvas = within(canvasElement)
  const subject = await canvas.findByTestId('feedback-subject')
  await waitFor(() => expect(subject).toBeEnabled())
  await userEvent.type(subject, 'زر الحفظ لا يستجيب')
  await userEvent.type(await canvas.findByTestId('feedback-body'), 'عند الضغط على حفظ في صفحة المهام لا يحدث شيء.')
  await userEvent.click(canvas.getByTestId('feedback-submit'))
  return canvas
}

export const Empty: Story = { name: 'فارغ: الإرسال معطّل' }

export const Sent: Story = {
  name: 'بعد الإرسال: رقم الطلب والمتابعة',
  play: async ({ canvasElement }) => {
    const canvas = await fillAndSend(canvasElement)
    await expect(await canvas.findByTestId('feedback-ticket')).toHaveTextContent('TCK-00418')
    await expect(canvas.getByTestId('feedback-follow-up')).toHaveAttribute('href', 'https://support.example.com/tickets/TCK-00418')
  },
}

export const Unavailable: Story = {
  name: 'تعذّر الإرسال: رسالة واحدة',
  parameters: { msw: { handlers: { api: [feedbackConfig(true), feedbackRefused(502, 'feedback_unavailable')] } } },
  play: async ({ canvasElement }) => {
    const canvas = await fillAndSend(canvasElement)
    await expect(await canvas.findByTestId('feedback-error')).toBeVisible()
  },
}
