import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SalesQuoteDocument from '../../app/components/sales/SalesQuoteDocument.vue'
import { storyContext } from '../support/context'
import { publicQuote } from './salesFixtures'

const meta = {
  title: 'Sales/SalesQuoteDocument',
  component: SalesQuoteDocument,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/quote/[id].vue:106', 'عرض السعر كما يقرؤه العميل: بياناته وبنوده وإجمالياته وشروطه.') },
  args: { quote: publicQuote },
} satisfies Meta<typeof SalesQuoteDocument>
export default meta
type Story = StoryObj<typeof meta>

export const Quotation: Story = { name: 'عرض سعر' }
export const WithoutValidityAndTerms: Story = { name: 'بلا صلاحية ولا شروط', args: { quote: { ...publicQuote, validity_date: null, terms: '' } } }

export const Subscription: Story = { name: 'عرض اشتراك', args: { quote: { ...publicQuote, subscription_terms: { cycle: 'quarterly', founding_ends_on: '2027-01-15' } } } }
export const ExpiredSubscription: Story = { name: 'عرض اشتراك منتهي الصلاحية', args: { quote: { ...publicQuote, expired: true, can_accept: false, subscription_terms: { cycle: 'yearly', founding_ends_on: '2027-01-15' } } } }
