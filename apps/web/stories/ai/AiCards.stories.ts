import type { Meta, StoryObj } from '@storybook/vue3-vite'
import AiConfirmCard from '../../app/components/ai/AiConfirmCard.vue'
import AiDraftCard from '../../app/components/ai/AiDraftCard.vue'
import AiHandoffLine from '../../app/components/ai/AiHandoffLine.vue'
import AiLimitNotice from '../../app/components/ai/AiLimitNotice.vue'
import AiRecordCards from '../../app/components/ai/AiRecordCards.vue'
import AiToolTrace from '../../app/components/ai/AiToolTrace.vue'
import AiWithheldLine from '../../app/components/ai/AiWithheldLine.vue'
import { storyContext } from '../support/context'

const page = storyContext('apps/web/app/pages/ai/index.vue')

const meta = {
  title: 'Ai/Cards',
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...page },
} satisfies Meta
export default meta
type Story = StoryObj<typeof meta>

const wrap = (components: Record<string, unknown>, template: string, setup?: () => Record<string, unknown>) => () => ({ components, setup: setup ?? (() => ({})), template: `<div class="mx-auto flex max-w-2xl flex-col gap-4">${template}</div>` })

export const ConfirmPending: Story = {
  name: 'تأكيد: بانتظار القرار',
  render: wrap({ AiConfirmCard }, '<AiConfirmCard summary="سأغيّر حالة المهمة «تقرير الربع» (رقم 12، مشروع «بوابة العملاء») إلى «منجز»" state="pending" />'),
}
export const ConfirmApproved: Story = {
  name: 'تأكيد: نُفّذ',
  render: wrap({ AiConfirmCard }, '<AiConfirmCard summary="سأغيّر حالة المهمة «تقرير الربع» (رقم 12، مشروع «بوابة العملاء») إلى «منجز»" state="approved" />'),
}
export const ConfirmRejected: Story = {
  name: 'تأكيد: أُلغي',
  render: wrap({ AiConfirmCard }, '<AiConfirmCard summary="سأغيّر حالة المهمة «تقرير الربع» (رقم 12، مشروع «بوابة العملاء») إلى «منجز»" state="rejected" />'),
}

export const ConfirmExecuting: Story = {
  name: 'تأكيد: يُنفَّذ من طلب سابق',
  render: wrap({ AiConfirmCard }, '<AiConfirmCard summary="سأغيّر حالة المهمة «تقرير الربع» (رقم 12، مشروع «بوابة العملاء») إلى «منجز»" state="pending" disabled note="بدأ تنفيذه من طلب سابق. حدّث الصفحة بعد قليل لتعرف نتيجته." />'),
}

export const ConfirmSetting: Story = {
  name: 'تأكيد: تغيير إعداد',
  render: wrap({ AiConfirmCard }, '<AiConfirmCard summary="سأغيّر إعداد «رؤية العملاء الجدد» من «المالك فقط» إلى «كل الفريق»" state="pending" />'),
}
export const ConfirmRead: Story = {
  name: 'تأكيد: تشغيل قراءة',
  render: wrap({ AiConfirmCard }, '<AiConfirmCard read summary="يعرض مهام المستخدم الحالي مع حالتها ومواعيدها وهل هي متأخرة" state="pending" />'),
}
export const ConfirmUnavailable: Story = {
  name: 'تأكيد: تعذّر عرض التفاصيل',
  render: wrap({ AiConfirmCard }, '<AiConfirmCard :summary="null" state="pending" />'),
}

export const Handoff: Story = {
  name: 'تحويل إلى وكيل متخصص',
  render: wrap({ AiHandoffLine }, '<AiHandoffLine name="وكيل الموارد البشرية" />'),
}

export const Withheld: Story = {
  name: 'حجب بيانات حساسة: من الرسالة ومن القراءة',
  render: wrap({ AiWithheldLine }, '<AiWithheldLine source="message" /><AiWithheldLine source="tool" />'),
}

export const DraftPending: Story = {
  name: 'مسودة: بانتظار المراجعة',
  render: wrap({ AiDraftCard }, '<AiDraftCard summary="مسودة مشروع باسم «بوابة العملاء»، وفيها: الوصف، معايير النجاح، 3 أهداف" state="pending" />'),
}
export const DraftApproved: Story = {
  name: 'مسودة: أُرسلت',
  render: wrap({ AiDraftCard }, '<AiDraftCard summary="مسودة مشروع باسم «بوابة العملاء»، وفيها: الوصف، معايير النجاح، 3 أهداف" state="approved" />'),
}
export const DraftRejected: Story = {
  name: 'مسودة: تُجوهلت',
  render: wrap({ AiDraftCard }, '<AiDraftCard summary="مسودة مشروع باسم «بوابة العملاء»، وفيها: الوصف، معايير النجاح، 3 أهداف" state="rejected" />'),
}

export const DraftUnavailable: Story = {
  name: 'مسودة: تعذّر عرض التفاصيل',
  render: wrap({ AiDraftCard }, '<AiDraftCard :summary="null" state="pending" />'),
}

export const LimitMonthly: Story = {
  name: 'حد: الرسائل الشهرية',
  render: wrap({ AiLimitNotice }, '<AiLimitNotice limit="messages_monthly" />'),
}
export const LimitToolCalls: Story = {
  name: 'حد: عدد الأدوات',
  render: wrap({ AiLimitNotice }, '<AiLimitNotice limit="max_tool_calls" />'),
}
export const LimitSteps: Story = {
  name: 'حد: عدد الخطوات',
  render: wrap({ AiLimitNotice }, '<AiLimitNotice limit="max_steps" />'),
}
export const LimitTimeout: Story = {
  name: 'حد: المهلة',
  render: wrap({ AiLimitNotice }, '<AiLimitNotice limit="timeout" />'),
}
export const LimitBalanceEmpty: Story = {
  name: 'حد: نفاد الرصيد',
  render: wrap({ AiLimitNotice }, '<AiLimitNotice limit="balance_empty" resets-at="2026-12-01T00:00:00Z" />'),
}

const records = [
  { type: 'project', id: 12, label: 'بوابة العملاء' },
  { type: 'task', id: 5, label: 'تقرير الربع الثالث' },
  { type: 'meeting', id: 9, label: 'اجتماع المتابعة الأسبوعي' },
]
export const RecordCards: Story = {
  name: 'بطاقات السجلات',
  render: wrap({ AiRecordCards }, '<AiRecordCards :records="records" />', () => ({ records })),
}

export const ToolTraceStates: Story = {
  name: 'أثر الأداة: كل الحالات',
  render: wrap(
    { AiToolTrace },
    '<AiToolTrace summary="يعرض مهام المستخدم الحالي مع حالتها ومواعيدها وهل هي متأخرة" state="running" /><AiToolTrace summary="يعرض مهام المستخدم الحالي مع حالتها ومواعيدها وهل هي متأخرة" state="ok" /><AiToolTrace summary="يعرض مهام المستخدم الحالي مع حالتها ومواعيدها وهل هي متأخرة" state="denied" /><AiToolTrace summary="يعرض المشاريع التي يراها المستخدم مع حالتها ونسبة إنجازها" state="failed" /><AiToolTrace summary="يعرض مهام المستخدم الحالي مع حالتها ومواعيدها وهل هي متأخرة" state="stalled" /><AiToolTrace :summary="null" state="stalled" />',
  ),
}
