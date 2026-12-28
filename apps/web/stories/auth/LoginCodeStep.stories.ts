import { ref, watch } from 'vue'
import type { Meta, StoryObj } from '@storybook/vue3-vite'
import type { LoginChannel, LoginChannels } from '@liwan/contracts'
import LoginCodeStep from '../../app/components/auth/LoginCodeStep.vue'
import { storyContext } from '../support/context'

const twoChannels: LoginChannels = { channels: ['sms', 'email'], sms_available: true, has_mobile: true, has_email: true }
const emailOnly: LoginChannels = { channels: ['email'], sms_available: false, has_mobile: false, has_email: true }

const meta = {
  title: 'Auth/LoginCodeStep',
  component: LoginCodeStep,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/login.vue:290', 'الخطوة الثانية في تسجيل الدخول: اختيار قناة إرسال الرمز ثم إدخال الرمز المرسل.'),
  },
  args: {
    channels: twoChannels,
    channel: 'sms',
    sent: null,
    wait: null,
    pending: false,
    error: null,
  },
  render: args => ({
    components: { LoginCodeStep },
    setup() {
      const selected = ref<LoginChannel | null>(args.channel)
      watch(() => args.channel, next => { selected.value = next })
      return { args, selected, select: (next: LoginChannel) => { selected.value = next } }
    },
    template: '<div class="mx-auto w-full max-w-[420px]"><LoginCodeStep v-bind="args" :channel="selected" @select="select" /></div>',
  }),
} satisfies Meta<typeof LoginCodeStep>
export default meta
type Story = StoryObj<typeof meta>

export const ChooseSms: Story = { name: 'اختيار القناة — رسالة نصية' }

export const ChooseEmail: Story = {
  name: 'اختيار القناة — بريد إلكتروني',
  args: { channel: 'email' },
}

export const SentToSms: Story = {
  name: 'بعد الإرسال إلى الجوال',
  args: {
    channel: 'sms',
    sent: { channel: 'sms', destination: '***011', resend_after: 60 },
    wait: { seconds: 60 },
  },
}

export const SentToEmailReady: Story = {
  name: 'بعد الإرسال إلى البريد — إعادة الإرسال متاحة',
  args: {
    channel: 'email',
    sent: { channel: 'email', destination: 's***@acme.sa', resend_after: 0 },
    wait: null,
  },
}

export const SingleChannelEmailOnly: Story = {
  name: 'قناة واحدة فقط (البريد)',
  args: {
    channels: emailOnly,
    channel: 'email',
    sent: { channel: 'email', destination: 's***@acme.sa', resend_after: 60 },
    wait: { seconds: 60 },
  },
}

export const WithError: Story = {
  name: 'رسالة رفض',
  args: {
    channel: 'email',
    sent: { channel: 'email', destination: 's***@acme.sa', resend_after: 0 },
    wait: null,
    error: 'رمز التحقق غير صحيح أو انتهت صلاحيته',
  },
}
