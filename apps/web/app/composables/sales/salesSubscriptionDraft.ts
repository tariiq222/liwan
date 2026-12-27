import {
  SalesOrderSubscriptionPutSchema,
  type SalesOrderSubscriptionPut,
  type SalesSubscriptionTerms,
  type SubscriptionCycle,
} from '@liwan/contracts'
import { companyDay } from '../../utils/companyDay'

export interface SalesSubscriptionDraft {
  cycle: SubscriptionCycle
  foundingEndsOn: string | null
  adminName: string
  adminLogin: string
  /** Blank while the seller leaves the workspace address to be generated. */
  workspaceSlug: string
}

export interface SalesSubscriptionDraftErrors {
  cycle: boolean
  foundingEndsOn: boolean
  adminName: boolean
  adminLogin: boolean
  workspaceSlug: boolean
}

export function salesSubscriptionDraftFromTerms(terms: SalesSubscriptionTerms | null): SalesSubscriptionDraft {
  return {
    cycle: terms?.cycle ?? 'monthly',
    foundingEndsOn: terms?.founding_ends_on ?? null,
    adminName: terms?.admin_name ?? '',
    adminLogin: terms?.admin_login ?? '',
    workspaceSlug: terms?.workspace_slug ?? '',
  }
}

function rawSubscriptionBody(draft: SalesSubscriptionDraft) {
  return {
    cycle: draft.cycle,
    founding_ends_on: draft.foundingEndsOn ?? '',
    admin_name: draft.adminName,
    admin_login: draft.adminLogin,
    ...(draft.workspaceSlug.trim() ? { workspace_slug: draft.workspaceSlug } : {}),
  }
}

export function validateSalesSubscriptionDraft(draft: SalesSubscriptionDraft, today: string = companyDay()): SalesSubscriptionDraftErrors {
  const parsed = SalesOrderSubscriptionPutSchema.safeParse(rawSubscriptionBody(draft))
  const failed = new Set(parsed.success ? [] : parsed.error.issues.map(issue => issue.path[0]))
  return {
    cycle: failed.has('cycle'),
    foundingEndsOn: failed.has('founding_ends_on') || !draft.foundingEndsOn || draft.foundingEndsOn < today,
    adminName: failed.has('admin_name'),
    adminLogin: failed.has('admin_login'),
    workspaceSlug: failed.has('workspace_slug'),
  }
}

export function hasSalesSubscriptionDraftErrors(errors: SalesSubscriptionDraftErrors): boolean {
  return errors.cycle || errors.foundingEndsOn || errors.adminName || errors.adminLogin || errors.workspaceSlug
}

export function salesSubscriptionPutBody(draft: SalesSubscriptionDraft): SalesOrderSubscriptionPut {
  return SalesOrderSubscriptionPutSchema.parse(rawSubscriptionBody(draft))
}

export function salesSubscriptionDraftSnapshot(draft: SalesSubscriptionDraft): string {
  return JSON.stringify(draft)
}
