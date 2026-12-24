import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import IntegrationEndpointEventTypes from '../../app/components/settings/IntegrationEndpointEventTypes.vue'
import { storyContext } from '../support/context'
import { eventTypes } from './integrationFixtures'

const meta = {
  title: 'Settings/IntegrationEndpointEventTypes', component: IntegrationEndpointEventTypes,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/settings/IntegrationEndpointForm.vue:82', 'اختيار أحداث النقطة مجمّعة حسب التطبيق الذي يسجّلها، مع إبقاء حدث لم يعد متاحًا ظاهرًا ليُلغى.') },
  args: { items: eventTypes.items, disabled: false },
  render: args => ({ components: { IntegrationEndpointEventTypes }, setup: () => ({ chosen: ref<string[]>([...(args.modelValue ?? [])]), items: args.items, disabled: args.disabled }), template: '<div class="max-w-xl"><IntegrationEndpointEventTypes v-model="chosen" :items="items" :disabled="disabled" /></div>' }),
} satisfies Meta<typeof IntegrationEndpointEventTypes>
export default meta
type Story = StoryObj<typeof meta>

export const NothingChosen: Story = { name: 'بلا اختيار', args: { modelValue: [] } }
export const SomeChosen: Story = { name: 'اختيار جزئي', args: { modelValue: ['finance.invoice.paid', 'subscription.created'] } }
export const WithUnavailable: Story = { name: 'حدث لم يعد متاحًا', args: { modelValue: ['finance.invoice.paid', 'hr.leave.approved'] } }
export const Disabled: Story = { name: 'معطّل أثناء الحفظ', args: { modelValue: ['subscription.created'], disabled: true } }
export const NoTypes: Story = { name: 'لا أحداث', args: { items: [], modelValue: [] } }
