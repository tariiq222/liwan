import { describe, expect, it } from 'vitest'
import {
  FinanceFiscalPositionCreateSchema,
  FinanceFiscalPositionPatchSchema,
  type FinanceFiscalPositionDetail,
} from '@liwan/contracts'
import {
  canArchiveFiscalPosition,
  canEditFiscalPosition,
  fiscalPositionCreate,
  fiscalPositionDraft,
  fiscalPositionDraftDirty,
  fiscalPositionErrorReason,
  fiscalPositionMappingProblem,
  fiscalPositionPatch,
  fiscalPositionValid,
  isAncestorFiscalPosition,
  newFiscalPositionMapping,
} from '../fiscalPositionForms'

const COMPANY = { id: 1, name: 'شركة المثال' }

const PROTECTED_POS: FinanceFiscalPositionDetail = {
  id: 2,
  name: 'التصدير والخارج',
  active: true,
  company: COMPANY,
  auto_apply: true,
  protected: true,
  revision: 5,
  mappings: [
    { source: { id: 10, name: 'Sales 15%' }, destination: { id: 11, name: 'Export 0%' }, protected: true },
  ],
  member_taxes: [{ id: 15, name: 'Member tax' }],
}

const MANUAL_POS: FinanceFiscalPositionDetail = {
  id: 3,
  name: 'Free zone',
  active: true,
  company: COMPANY,
  auto_apply: false,
  protected: false,
  revision: 2,
  mappings: [
    { source: { id: 10, name: 'Sales 15%' }, destination: { id: 12, name: 'Zero dedicated' }, protected: false },
  ],
  member_taxes: [],
}

describe('fiscalPositionForms', () => {
  it('detects incomplete, self-mapping, duplicate and cycle mapping problems', () => {
    expect(fiscalPositionMappingProblem([])).toBeNull()
    expect(fiscalPositionMappingProblem([{ key: 1, sourceTaxId: 10, destinationTaxId: null, protected: false }])).toBe('incomplete')
    expect(fiscalPositionMappingProblem([{ key: 1, sourceTaxId: 10, destinationTaxId: 10, protected: false }])).toBe('self')
    expect(fiscalPositionMappingProblem([
      { key: 1, sourceTaxId: 10, destinationTaxId: 12, protected: false },
      { key: 2, sourceTaxId: 10, destinationTaxId: 12, protected: false },
    ])).toBe('duplicate')
    expect(fiscalPositionMappingProblem([
      { key: 1, sourceTaxId: 10, destinationTaxId: 12, protected: false },
      { key: 2, sourceTaxId: 12, destinationTaxId: 13, protected: false },
    ])).toBe('cycle')
    // Fan-out from one source to two distinct destinations is valid.
    expect(fiscalPositionMappingProblem([
      { key: 1, sourceTaxId: 10, destinationTaxId: 12, protected: false },
      { key: 2, sourceTaxId: 10, destinationTaxId: 13, protected: false },
    ])).toBeNull()
  })

  it('builds a strict create body and validates name + mappings', () => {
    const empty = fiscalPositionDraft()
    expect(fiscalPositionValid(empty)).toBe(false)
    empty.name = ' Special Zone '
    expect(fiscalPositionValid(empty)).toBe(true)
    expect(FinanceFiscalPositionCreateSchema.parse(fiscalPositionCreate(empty))).toEqual({ name: 'Special Zone', mappings: [] })

    const row = newFiscalPositionMapping()
    row.sourceTaxId = 10
    row.destinationTaxId = 12
    empty.mappings.push(row)
    expect(FinanceFiscalPositionCreateSchema.parse(fiscalPositionCreate(empty))).toEqual({
      name: 'Special Zone',
      mappings: [{ source_tax_id: 10, destination_tax_id: 12 }],
    })
  })

  it('sends minimal revision-checked PATCH payloads and never renames a protected position', () => {
    const manualDraft = fiscalPositionDraft(MANUAL_POS)
    expect(fiscalPositionPatch(MANUAL_POS, manualDraft)).toBeNull()
    manualDraft.name = 'Free zone updated'
    expect(FinanceFiscalPositionPatchSchema.parse(fiscalPositionPatch(MANUAL_POS, manualDraft))).toEqual({
      revision: 2,
      name: 'Free zone updated',
    })

    const protectedDraft = fiscalPositionDraft(PROTECTED_POS)
    protectedDraft.name = 'Attempted rename'
    expect(fiscalPositionPatch(PROTECTED_POS, protectedDraft)).toBeNull()
    protectedDraft.mappings.push({ key: 99, sourceTaxId: 20, destinationTaxId: 21, protected: false })
    const patch = fiscalPositionPatch(PROTECTED_POS, protectedDraft)
    expect(patch).not.toHaveProperty('name')
    expect(FinanceFiscalPositionPatchSchema.parse(patch)).toEqual({
      revision: 5,
      mappings: [
        { source_tax_id: 10, destination_tax_id: 11 },
        { source_tax_id: 20, destination_tax_id: 21 },
      ],
    })
  })

  it('tracks dirty state ignoring row keys', () => {
    const a = fiscalPositionDraft(MANUAL_POS)
    const b = fiscalPositionDraft(MANUAL_POS)
    expect(fiscalPositionDraftDirty(a, b)).toBe(false)
    b.mappings[0]!.destinationTaxId = 13
    expect(fiscalPositionDraftDirty(a, b)).toBe(true)
  })

  it('distinguishes manageable own/child-branch positions from ancestor read-only positions', () => {
    const rootOnly = { company: { id: 1 }, companies: [{ id: 1 }], is_root_company: true }
    const rootWithBranch = { company: { id: 1 }, companies: [{ id: 1 }, { id: 2 }], is_root_company: true }
    const branchOnly = { company: { id: 2 }, companies: [{ id: 2 }], is_root_company: false }
    const multiCompanyInBranch = { company: { id: 2 }, companies: [{ id: 1 }, { id: 2 }], is_root_company: false }
    const branchManualPos = { ...MANUAL_POS, id: 4, company: { id: 2, name: 'الفرع' } }
    const branchProtectedPos = { ...PROTECTED_POS, id: 5, company: { id: 2, name: 'الفرع' } }

    // Root session owns company 1 and has no ancestors: child branch positions in scope are editable, never mislabeled.
    expect(isAncestorFiscalPosition(MANUAL_POS, rootOnly)).toBe(false)
    expect(canEditFiscalPosition(MANUAL_POS, rootOnly, true)).toBe(true)
    expect(canEditFiscalPosition(MANUAL_POS, rootOnly, false)).toBe(false)
    expect(canEditFiscalPosition(PROTECTED_POS, rootOnly, true)).toBe(true)
    expect(canArchiveFiscalPosition(MANUAL_POS, rootOnly, true)).toBe(true)
    expect(canArchiveFiscalPosition(PROTECTED_POS, rootOnly, true)).toBe(false)

    // Inherited parent manager working in root can edit and archive child branch positions.
    expect(isAncestorFiscalPosition(branchManualPos, rootWithBranch)).toBe(false)
    expect(canEditFiscalPosition(branchManualPos, rootWithBranch, true)).toBe(true)
    expect(canArchiveFiscalPosition(branchManualPos, rootWithBranch, true)).toBe(true)
    expect(canEditFiscalPosition(branchProtectedPos, rootWithBranch, true)).toBe(true)
    expect(canArchiveFiscalPosition(branchProtectedPos, rootWithBranch, true)).toBe(false)
    // Root manager without membership in an unrelated company stays fail-closed.
    expect(canEditFiscalPosition(branchManualPos, rootOnly, true)).toBe(false)

    // Branch-only manager sees root position as ancestor read-only and owns its own branch position.
    expect(isAncestorFiscalPosition(MANUAL_POS, branchOnly)).toBe(true)
    expect(canEditFiscalPosition(MANUAL_POS, branchOnly, true)).toBe(false)
    expect(canArchiveFiscalPosition(MANUAL_POS, branchOnly, true)).toBe(false)
    expect(isAncestorFiscalPosition(branchManualPos, branchOnly)).toBe(false)
    expect(canEditFiscalPosition(branchManualPos, branchOnly, true)).toBe(true)
    expect(canArchiveFiscalPosition(branchManualPos, branchOnly, true)).toBe(true)

    // Multi-company manager switched into a branch session still sees root position as ancestor read-only.
    expect(isAncestorFiscalPosition(MANUAL_POS, multiCompanyInBranch)).toBe(true)
    expect(canEditFiscalPosition(MANUAL_POS, multiCompanyInBranch, true)).toBe(false)
    expect(canArchiveFiscalPosition(MANUAL_POS, multiCompanyInBranch, true)).toBe(false)

    // Unloaded session is never editable or ancestor-flagged.
    expect(isAncestorFiscalPosition(MANUAL_POS, null)).toBe(false)
    expect(canEditFiscalPosition(MANUAL_POS, null, true)).toBe(false)
  })

  it('extracts structured details.reason before falling back to code', () => {
    expect(fiscalPositionErrorReason({ code: 'invalid', details: { reason: 'shared_tax_mapping' } })).toBe('shared_tax_mapping')
    expect(fiscalPositionErrorReason({ code: 'conflict' })).toBe('conflict')
    expect(fiscalPositionErrorReason(null)).toBeNull()
  })
})
