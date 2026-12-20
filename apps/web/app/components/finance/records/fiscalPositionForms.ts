import type {
  FinanceFiscalPosition,
  FinanceFiscalPositionCreate,
  FinanceFiscalPositionDetail,
  FinanceFiscalPositionMappingInput,
  FinanceFiscalPositionPatch,
} from '@liwan/contracts'

export interface FiscalPositionMappingRow {
  key: number
  sourceTaxId: number | null
  destinationTaxId: number | null
  protected: boolean
}

export interface FiscalPositionDraft {
  name: string
  mappings: FiscalPositionMappingRow[]
}

export type FiscalPositionMappingProblem = 'incomplete' | 'self' | 'duplicate' | 'cycle'

let nextMappingKey = 1

export function newFiscalPositionMapping(): FiscalPositionMappingRow {
  return { key: nextMappingKey++, sourceTaxId: null, destinationTaxId: null, protected: false }
}

export function fiscalPositionDraft(position?: FinanceFiscalPositionDetail): FiscalPositionDraft {
  return {
    name: position?.name ?? '',
    mappings: position
      ? position.mappings.map(edge => ({
          key: nextMappingKey++,
          sourceTaxId: edge.source.id,
          destinationTaxId: edge.destination.id,
          protected: edge.protected,
        }))
      : [],
  }
}

export function fiscalPositionMappingProblem(rows: readonly FiscalPositionMappingRow[]): FiscalPositionMappingProblem | null {
  const seen = new Set<string>()
  const sources = new Set<number>()
  const destinations = new Set<number>()
  for (const row of rows) {
    if (row.sourceTaxId === null || row.destinationTaxId === null) return 'incomplete'
    if (row.sourceTaxId === row.destinationTaxId) return 'self'
    const pair = `${row.sourceTaxId}:${row.destinationTaxId}`
    if (seen.has(pair)) return 'duplicate'
    seen.add(pair)
    sources.add(row.sourceTaxId)
    destinations.add(row.destinationTaxId)
  }
  for (const src of sources) {
    if (destinations.has(src)) return 'cycle'
  }
  return null
}

export function fiscalPositionValid(draft: FiscalPositionDraft): boolean {
  return draft.name.trim() !== '' && fiscalPositionMappingProblem(draft.mappings) === null
}

function mappingInputs(rows: readonly FiscalPositionMappingRow[]): FinanceFiscalPositionMappingInput[] {
  return rows.map(row => ({
    source_tax_id: row.sourceTaxId!,
    destination_tax_id: row.destinationTaxId!,
  }))
}

function canonicalMappings(edges: readonly FinanceFiscalPositionMappingInput[]): string {
  return JSON.stringify(
    [...edges].sort((a, b) => a.source_tax_id - b.source_tax_id || a.destination_tax_id - b.destination_tax_id),
  )
}

export function fiscalPositionCreate(draft: FiscalPositionDraft): FinanceFiscalPositionCreate {
  return {
    name: draft.name.trim(),
    mappings: mappingInputs(draft.mappings),
  }
}

/**
 * Builds the minimal PATCH payload with the revision the screen read.
 * Protected automatic positions never send `name` (the server refuses renaming them).
 */
export function fiscalPositionPatch(
  position: FinanceFiscalPositionDetail,
  draft: FiscalPositionDraft,
): FinanceFiscalPositionPatch | null {
  const trimmed = draft.name.trim()
  const nameChanged = !position.protected && trimmed !== position.name
  const proposed = mappingInputs(draft.mappings)
  const existing = position.mappings.map(edge => ({
    source_tax_id: edge.source.id,
    destination_tax_id: edge.destination.id,
  }))
  const mappingsChanged = canonicalMappings(proposed) !== canonicalMappings(existing)
  if (!nameChanged && !mappingsChanged) return null
  return {
    revision: position.revision,
    ...(nameChanged ? { name: trimmed } : {}),
    ...(mappingsChanged ? { mappings: proposed } : {}),
  }
}

export function fiscalPositionDraftDirty(draft: FiscalPositionDraft, baseline: FiscalPositionDraft): boolean {
  const flat = (value: FiscalPositionDraft) => JSON.stringify({
    name: value.name,
    mappings: value.mappings.map(({ key: _key, ...row }) => row),
  })
  return flat(draft) !== flat(baseline)
}

export interface FiscalPositionSession {
  company: { id: number }
  companies?: readonly { id: number }[]
  is_root_company?: boolean
}

/**
 * True when a visible fiscal position belongs to a strict ancestor company of the working session.
 * A root company has no ancestors, so any other company visible from a root session is a child branch in scope;
 * from a branch session, another visible company is an ancestor and read-only.
 */
export function isAncestorFiscalPosition(
  position: Pick<FinanceFiscalPosition, 'company'>,
  session: FiscalPositionSession | null | undefined,
): boolean {
  if (!session) return false
  if (position.company.id === session.company.id) return false
  return session.is_root_company !== true
}

/**
 * A fiscal position can be edited by a tax manager when its owning company is in the session's manageable scope:
 * the working company itself, or a child branch visible from an inherited root session whose membership the user holds.
 * Ancestor positions viewed from a branch session stay read-only, matching backend `_require_manage_owner`.
 */
export function canEditFiscalPosition(
  position: Pick<FinanceFiscalPosition, 'company'>,
  session: FiscalPositionSession | null | undefined,
  canManage: boolean,
): boolean {
  if (!canManage || !session) return false
  if (position.company.id === session.company.id) return true
  if (session.is_root_company !== true) return false
  return (session.companies ?? []).some(company => company.id === position.company.id)
}

/** Automatic/protected localization positions cannot be archived. */
export function canArchiveFiscalPosition(
  position: Pick<FinanceFiscalPosition, 'company' | 'protected'>,
  session: FiscalPositionSession | null | undefined,
  canManage: boolean,
): boolean {
  return canEditFiscalPosition(position, session, canManage) && !position.protected
}

export function fiscalPositionErrorReason(error: unknown): string | null {
  if (!error || typeof error !== 'object') return null
  const details = 'details' in error && error.details && typeof error.details === 'object'
    ? (error.details as Record<string, unknown>)
    : undefined
  if (typeof details?.reason === 'string') return details.reason
  if ('code' in error && typeof (error as { code: unknown }).code === 'string') {
    return (error as { code: string }).code
  }
  return null
}
