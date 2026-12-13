import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import TelephonyPromptManager from '../../app/components/telephony/TelephonyPromptManager.vue'
import { storyContext } from '../support/context'
import { ivrConfig, ivrPrompts } from './telephonyIvrFixtures'
const meta = {
 title: 'Settings/TelephonyPromptManager', component: TelephonyPromptManager,
 parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/telephony/TelephonyIvrWorkspace.vue:112', 'رفع التسجيلات والاستماع وحماية التسجيلات المرتبطة من الإزالة.'), msw: { handlers: [http.get('/api/v1/telephony/prompts/:id/preview', () => HttpResponse.json({ contentBase64: 'UklGRiYAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQIAAAAAAA==' }))] } },
 args: { prompts: ivrPrompts, configs: [ivrConfig], disabled: false },
 render: args => ({ components: { TelephonyPromptManager }, setup: () => ({ args }), template: '<div dir="rtl" lang="ar" class="max-w-4xl"><TelephonyPromptManager v-bind="args" /></div>' }),
} satisfies Meta<typeof TelephonyPromptManager>
export default meta
type Story = StoryObj<typeof meta>
export const ReadyAndReferenced: Story = { name: 'تسجيلات جاهزة ومحمية بالمراجع' }
export const Empty: Story = { name: 'رفع أول تسجيل', args: { prompts: [] } }
export const ReadOnly: Story = { name: 'للقراءة فقط', args: { disabled: true } }
