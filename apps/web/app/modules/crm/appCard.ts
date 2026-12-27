import type { AppCard } from '../types'
import { crmSummary } from './summary'

const CAPABILITY = 'crm.leads.read'

/** The agent block of the CRM dashboard: follow-ups due now and opportunities that arrived today. */
export const crmAppCard: AppCard = {
  category: 'sales',
  plan: 'addon',
  surface: 'navy',
  figures: [
    { labelKey: 'launcher.figures.crm.due', capability: CAPABILITY, ...crmSummary(response => response.agent.due_now) },
    { labelKey: 'launcher.figures.crm.today', capability: CAPABILITY, ...crmSummary(response => response.agent.new_today) },
  ],
}
