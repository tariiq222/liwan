import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import ImageUploadField from '../../app/components/shared/form/ImageUploadField.vue'
import { storyContext } from '../support/context'

const meta = {
  title: 'Shared/ImageUploadField',
  component: ImageUploadField,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/components/products/ProductForm.vue:225', 'حقل صورة مشترك (صورة المنتج وشعار العميل): اختيار ملف JPEG أو PNG ومعاينته قبل الحفظ، أو حذف الصورة المحفوظة. الخادم لا يعيد الملف المحفوظ فلا معاينة له، وغير المعدّلة لا تُرسل.'),
  },
  args: { modelValue: { kind: 'keep' }, stored: false, keys: 'products.form.image' },
  render: args => ({
    components: { ImageUploadField },
    setup: () => ({ args, change: ref(args.modelValue) }),
    template: '<div class="max-w-xl"><ImageUploadField v-bind="args" v-model="change" /></div>',
  }),
} satisfies Meta<typeof ImageUploadField>
export default meta
type Story = StoryObj<typeof meta>

export const NoImage: Story = { name: 'بلا صورة' }
export const Stored: Story = { name: 'له صورة محفوظة', args: { stored: true } }
export const WillRemove: Story = { name: 'ستُحذف الصورة', args: { stored: true, modelValue: { kind: 'remove' } } }
export const Disabled: Story = { name: 'معطّل', args: { stored: true, disabled: true } }
export const Refused: Story = { name: 'رفضها الخادم', args: { error: 'لم يقبل النظام هذه الصورة. تأكد أنها JPEG أو PNG فعلًا' } }
export const CustomerLogo: Story = { name: 'شعار عميل (كلمات العميل)', args: { stored: true, keys: 'customers.form.logo' } }
