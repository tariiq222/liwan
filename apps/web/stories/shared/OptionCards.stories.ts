import { ref } from 'vue'
import type { Meta, StoryObj } from '@storybook/vue3-vite'
import OptionCards from '@liwan/ui/app/components/shared/form/OptionCards.vue'
import { storyContext } from '../support/context'

const meta = {
  title: 'Shared/OptionCards',
  component: OptionCards,
  parameters: {
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/components/settings/ProjectSettingsForm.vue:277', 'خيارات موصوفة، تعمل كمجموعة راديو أصلية وتبيّن سبب تعطيل الخيار.'),
  },
  args: {
    label: 'ضبط التغيير',
    modelValue: 'optional',
    options: [
      { value: 'off', label: 'متوقف', description: 'لا طلبات تغيير.' },
      { value: 'optional', label: 'اختياري', description: 'يمكن رفع الطلبات دون منع التعديل.' },
      { value: 'required', label: 'إلزامي', disabled: true, disabledReason: 'يتطلب تفعيل أداة الحوكمة.' },
    ],
  },
  render: args => ({
    components: { OptionCards },
    setup: () => ({ args, selected: ref(args.modelValue) }),
    template: '<OptionCards v-bind="args" v-model="selected" />',
  }),
} satisfies Meta<typeof OptionCards>

export default meta
type Story = StoryObj<typeof meta>
export const WithDisabledOption: Story = { name: 'خيارات مع سبب تعطيل' }
export const Locked: Story = {
  name: 'خيارات مقفلة',
  args: {
    options: [
      { value: 'included', label: 'السعر شامل الضريبة', description: 'يبقى الخيار المحفوظ بعد أول قيد محاسبي.', locked: true },
      { value: 'added', label: 'الضريبة تُضاف إلى السعر', description: 'لا يمكن تغييره بعد أول قيد محاسبي.', disabled: true, locked: true },
    ],
    modelValue: 'included',
  },
}
export const Busy: Story = {
  name: 'مشغولة — تتجاهل الاختيار وتحتفظ بالتركيز',
  args: { busy: true },
}
