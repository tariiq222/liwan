import type { Meta, StoryObj } from '@storybook/vue3-vite'
import StandingNotice from '../../app/components/subscription/StandingNotice.vue'
import { subscriptionStanding, type Standing } from '../../app/utils/subscriptionStanding'
import { storyContext } from '../support/context'

const money = { currency: 'SAR', exponent: 2, minor: 345_000 }
const invoice = { id: 'inv-1', order_id: 'order-1', kind: 'renewal' as const, status: 'issued' as const, total: money, period_start: '2027-01-14', due_at: '2027-01-14T21:00:00.000Z' }
const standing = (sub: { state: 'trialing' | 'suspended' | 'cancelled' | 'active'; trial_ends_at: string | null; used_period_unpaid?: boolean; first_invoice_void_on?: string | null }, invoices: typeof invoice[] | null, underReview = false) =>
  subscriptionStanding({ sub, invoices, underReview, now: new Date('2027-01-10T08:00:00.000Z') }) as Standing

const meta = { title: 'Subscription/StandingNotice', component: StandingNotice, parameters: { layout: 'padded', ...storyContext('apps/web/app/components/subscription/Overview.vue:113') },
  args: { canPay: true, canRequest: true, canExport: true, hydrated: true } } satisfies Meta<typeof StandingNotice>
export default meta
type Story = StoryObj<typeof meta>

const trialEnd = '2027-01-14T21:00:00.000Z'
/** More than seven days before the end: no invoice yet, and the notice says when it comes. */
export const TrialRunning: Story = { args: { standing: subscriptionStanding({ sub: { state: 'trialing', trial_ends_at: '2027-01-24T21:00:00.000Z' }, invoices: [], underReview: false, now: new Date('2027-01-10T08:00:00.000Z') }) as Standing } }
export const FirstInvoiceOpen: Story = { args: { standing: standing({ state: 'trialing', trial_ends_at: trialEnd }, [invoice]) } }
export const TransferUnderReview: Story = { args: { standing: standing({ state: 'trialing', trial_ends_at: trialEnd }, [invoice], true) } }
export const StoppedFirstInvoice: Story = { args: { standing: standing({ state: 'suspended', trial_ends_at: trialEnd, first_invoice_void_on: '2027-02-14' }, [invoice]) } }
export const UsedPeriodUnpaid: Story = { args: { standing: standing({ state: 'active', trial_ends_at: null, used_period_unpaid: true }, [invoice]) } }
export const StoppedUnpaidRenewal: Story = { args: { standing: standing({ state: 'suspended', trial_ends_at: null }, [{ ...invoice, period_start: '2027-02-14' }]) } }
export const Cancelled: Story = { args: { standing: standing({ state: 'cancelled', trial_ends_at: null }, []) } }
export const MemberWhoCannotPay: Story = { args: { standing: standing({ state: 'suspended', trial_ends_at: trialEnd }, [invoice]), canPay: false, canRequest: false, canExport: false } }
