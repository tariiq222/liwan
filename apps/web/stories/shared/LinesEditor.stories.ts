import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import { http, HttpResponse } from 'msw'
import { ProductPickListSchema } from '@liwan/contracts'
import LinesEditor from '../../app/components/shared/form/LinesEditor.vue'
import type { LineEditorLine } from '../../app/components/shared/form/lineEditor'
import { meWith } from '../products/productFixtures'
import { storyContext } from '../support/context'

const currency = { id: 2, name: 'SAR', symbol: 'ر.س' }
const pick = (id: number, name: string, unit: number) => ({
  id, name, code: null, type: 'service', unit_price: unit, amount_untaxed: unit, amount_tax: unit * 0.15, amount_total: unit * 1.15, currency,
})
const picks = ProductPickListSchema.parse({ items: [pick(1, 'باقة أساسية', 120), pick(2, 'باقة متقدمة', 280)], total: 2 })
const serve = { msw: { handlers: { api: [
  http.get('/api/v1/me', () => HttpResponse.json(meWith(['products.read']))),
  http.get('/api/v1/products/pick', () => HttpResponse.json(picks)),
] } } }

let key = 1
const line = (change: Partial<LineEditorLine> = {}): LineEditorLine => ({ key: key++, name: '', quantity: '1', priceUnit: '', discount: '0', productId: null, productName: '', ...change })
const filled = () => [
  line({ name: 'استشارة شهرية', quantity: '2', priceUnit: '150', discount: '10' }),
  line({ productId: 1, productName: 'باقة أساسية', name: 'باقة أساسية', quantity: '1', priceUnit: '120' }),
]

const meta = {
  title: 'Shared/LinesEditor',
  component: LinesEditor,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/finance/invoices/InvoiceForm.vue:404', 'محرر بنود المستندات المشترك: فواتير المالية وعروض أسعار المبيعات. بطاقة لكل بند بوصف وكمية وسعر وخصم ومبلغ، مع إضافة وحذف وترتيب اختياري ومنتج اختياري أو إلزامي وإجماليات.'), ...serve },
  args: {
    modelValue: filled(),
    idPrefix: 'story-line',
    productMode: 'optional',
    addActions: [{ kind: 'line', label: 'إضافة بند' }],
    createLine: () => line(),
    format: (amount: number) => amount.toFixed(2),
    minLines: 1,
    totals: [{ id: 'subtotal', label: 'المجموع قبل الضريبة', amount: 390 }],
    totalsNote: 'تُحسب الضريبة النهائية عند الحفظ.',
  },
  render: args => ({ components: { LinesEditor }, setup: () => ({ args, value: ref(args.modelValue) }), template: '<LinesEditor v-bind="args" v-model="value" />' }),
} satisfies Meta<typeof LinesEditor>
export default meta
type Story = StoryObj<typeof meta>

export const Invoice: Story = { name: 'فاتورة (سعر قابل للتحرير ومنتج اختياري)' }
export const Quotation: Story = {
  name: 'عرض سعر (منتج إلزامي وسعر للعرض فقط وترتيب)',
  args: {
    productMode: 'required',
    reorderable: true,
    minLines: 0,
    priceText: () => '120.00',
    priceHint: 'من قائمة المنتجات.',
    modelValue: [line({ productId: 1, productName: 'باقة أساسية', quantity: '3' }), line({ name: 'قسم الخدمات' }), line({ name: 'التسليم خلال أسبوع' })],
    textLine: l => l.productId ? null : { label: 'نص البند', multiline: false },
    heading: (_, index) => `بند ${index + 1}`,
    addActions: [{ kind: 'product', label: 'إضافة منتج' }, { kind: 'section', label: 'إضافة قسم', icon: 'i-lucide-heading' }],
  },
}
export const Errors: Story = { name: 'أخطاء', args: { errors: [{ name: 'اكتب وصف البند', quantity: 'كمية غير صحيحة' }, { priceUnit: 'سعر غير صحيح', discount: 'الخصم بين 0 و100' }] } }
export const Empty: Story = { name: 'بلا بنود', args: { modelValue: [], minLines: 0, totals: [] } }
export const Disabled: Story = { name: 'معطّل', args: { disabled: true } }
export const Unpriced: Story = { name: 'بلا أسعار (قالب)', args: { hidePrice: true, totals: [] } }
