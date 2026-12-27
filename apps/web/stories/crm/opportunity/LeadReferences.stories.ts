import type { Meta, StoryObj } from '@storybook/vue3-vite'
import type { CrmOpportunity } from '@liwan/contracts'
import LeadReferences from '../../../app/components/crm/opportunity/LeadReferences.vue'
import { storyContext } from '../../support/context'

type Reference = CrmOpportunity['references'][number]
const base: Reference = {
  kind: 'workspace', id: '1', title: 'مساحة عمل مؤسسة النخبة', state: 'active', detail: 'الخطة: الأساسية',
  url: 'https://example.com/records/1', expires_at: '2026-11-20T09:00:00Z', reported_at: '2026-10-20T09:00:00Z',
}
const states: Reference['state'][] = ['pending', 'active', 'ended', 'failed', 'refused']

const meta = {
  title: 'CRM/LeadReferences',
  component: LeadReferences,
  parameters: storyContext('apps/web/app/pages/crm/opportunities/[id].vue:408', 'السجلات الخارجية التي ربطها تكامل بالفرصة، للقراءة فقط: العنوان والحالة والتفاصيل وتاريخ الانتهاء والرابط.'),
  args: { references: [base] },
} satisfies Meta<typeof LeadReferences>
export default meta
type Story = StoryObj<typeof meta>

export const Single: Story = { name: 'سجل واحد' }
export const EveryState: Story = { name: 'كل الحالات', args: { references: states.map(state => ({ ...base, id: state, state })) } }
export const LongText: Story = { name: 'نص طويل', args: { references: [{ ...base, title: 'مساحة عمل '.repeat(20), detail: 'تفاصيل طويلة يرسلها التكامل كما هي. '.repeat(15) }] } }
export const MissingOptional: Story = { name: 'بلا تفاصيل ولا رابط ولا تاريخ', args: { references: [{ ...base, detail: null, url: null, expires_at: null }] } }
