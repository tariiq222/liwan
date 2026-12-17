import type { AppPersonalEntry } from '@/modules/types'

/** The locale key of the sentence an account service card shows when it holds nothing, by its entry id, then its section. */
export function personalEmptyStatusKey(entry: Pick<AppPersonalEntry, 'id' | 'section'>): string {
  switch (entry.id) {
    case 'hr-insurance': return 'account.emptyInsurance'
    case 'hr-assets': return 'account.emptyAssets'
    case 'hr-documents':
    case 'documents': return 'account.emptyDocuments'
    case 'hr-onboarding': return 'account.emptyOnboarding'
    case 'hr-warnings': return 'account.emptyWarnings'
  }
  switch (entry.section) {
    case 'pay': return 'account.emptyPay'
    case 'requests': return 'account.emptyRequests'
    case 'assets': return 'account.emptyAssets'
    case 'documents': return 'account.emptyDocuments'
    default: return 'account.emptyService'
  }
}
