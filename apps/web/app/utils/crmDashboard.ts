import type { CrmDashboard } from '@liwan/contracts'
import type { KpiTile } from '@liwan/ui/app/utils/kpiTile'
import { CRM_LIST_PATH } from './crmOpportunity'

type Translate = (key: string, named?: Record<string, unknown>) => string

const DASHBOARD_MONEY = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

function formatDashboardMoney(value: number, currency?: string | null): string {
  const formatted = DASHBOARD_MONEY.format(Number.isFinite(value) ? value : 0)
  return currency ? `${formatted} ${currency}` : formatted
}

/** The agent's four figures. "Due now" opens the due list; the money value has no link. */
export function agentKpiTiles(agent: CrmDashboard['agent'], t: Translate, currency?: string | null): KpiTile[] {
  return [
    { id: 'dueNow', label: t('crm.dashboard.agent.dueNow'), icon: 'i-lucide-phone-call', tone: agent.due_now ? 'warning' : 'neutral', value: agent.due_now, to: `${CRM_LIST_PATH}?due=1` },
    { id: 'newToday', label: t('crm.dashboard.agent.newToday'), icon: 'i-lucide-user-plus', tone: 'neutral', value: agent.new_today },
    { id: 'wonCount', label: t('crm.dashboard.agent.wonCount'), icon: 'i-lucide-circle-check', tone: 'success', value: agent.won_this_month.count },
    { id: 'wonValue', label: t('crm.dashboard.agent.wonValue'), icon: 'i-lucide-banknote', tone: 'success', value: formatDashboardMoney(agent.won_this_month.value, currency) },
  ]
}

/** The manager's figures; each count opens the list it counts. */
export function managerKpiTiles(manager: NonNullable<CrmDashboard['manager']>, t: Translate, currency?: string | null): KpiTile[] {
  return [
    { id: 'unassigned', label: t('crm.dashboard.manager.unassigned'), icon: 'i-lucide-user-x', tone: manager.unassigned ? 'warning' : 'neutral', value: manager.unassigned, to: `${CRM_LIST_PATH}?unassigned=1` },
    { id: 'needsManager', label: t('crm.dashboard.manager.needsManager'), icon: 'i-lucide-flag', tone: manager.needs_manager ? 'danger' : 'neutral', value: manager.needs_manager, to: `${CRM_LIST_PATH}?needs_manager=1` },
    { id: 'dueFollowUps', label: t('crm.dashboard.manager.dueFollowUps'), icon: 'i-lucide-phone-forwarded', tone: manager.due_follow_ups ? 'warning' : 'neutral', value: manager.due_follow_ups, to: `${CRM_LIST_PATH}?due=1` },
    { id: 'won', label: t('crm.dashboard.manager.won'), icon: 'i-lucide-circle-check', tone: 'success', value: manager.won_this_month.count, hint: t('crm.dashboard.manager.wonHint', { value: formatDashboardMoney(manager.won_this_month.value, currency) }) },
  ]
}

/** The opportunity list of one agent; `due` narrows it to the follow-ups due now. */
export const agentListHref = (userId: number, due = false) => `${CRM_LIST_PATH}?user_id=${userId}${due ? '&due=1' : ''}`

/** Won over total as a whole percent, 0 for a source with no records. */
export const conversionPercent = (won: number, total: number) => (total > 0 ? Math.round((won / total) * 100) : 0)
