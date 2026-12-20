import { describe, expect, it } from 'vitest'
import {
  FinanceActionBlockReasonSchema,
  FinanceAuditActionSchema,
  FinanceFiscalPositionCreateSchema,
  FinanceFiscalPositionDetailSchema,
  FinanceFiscalPositionErrorReasonSchema,
  FinanceFiscalPositionListSchema,
  FinanceFiscalPositionPatchSchema,
  FinanceFiscalPositionSchema,
  FinanceFiscalPositionTransitionSchema,
  FinanceInvoiceCreateSchema,
  FinanceInvoiceTaxPreviewRequestSchema,
  FinanceInvoiceTaxPreviewSchema,
  FinancePartnerCreateSchema,
  FinancePartnerDetailSchema,
  FinancePartnerPatchSchema,
  FinancePurchaseNatureSchema,
  FinanceTaxCreateSchema,
  FinanceTaxPatchSchema,
  FinanceTaxSchema,
} from '..'

const POSITION = {
  id: 3,
  name: 'Export Zone',
  active: true,
  company: { id: 1, name: 'Liwan Co' },
  auto_apply: false,
  protected: false,
  revision: 42,
}

const POSITION_DETAIL = {
  ...POSITION,
  mappings: [
    {
      source: { id: 10, name: '15% VAT' },
      destination: { id: 11, name: '0% Export' },
      protected: false,
    },
  ],
  member_taxes: [{ id: 12, name: 'Import VAT' }],
}

describe('fiscal position schemas', () => {
  it('parse list and detail shapes strictly', () => {
    expect(FinanceFiscalPositionSchema.parse(POSITION)).toEqual(POSITION)
    expect(FinanceFiscalPositionListSchema.parse({ items: [POSITION], total: 1 })).toEqual({ items: [POSITION], total: 1 })
    expect(FinanceFiscalPositionDetailSchema.parse(POSITION_DETAIL)).toEqual(POSITION_DETAIL)
    expect(() => FinanceFiscalPositionSchema.parse({ ...POSITION, country_id: 192 })).toThrow()
    expect(() => FinanceFiscalPositionDetailSchema.parse({ ...POSITION_DETAIL, extra: true })).toThrow()
  })

  it('validate create, patch and transition request bodies and reject forbidden fields', () => {
    const create = { name: 'Custom Manual', mappings: [{ source_tax_id: 10, destination_tax_id: 11 }] }
    expect(FinanceFiscalPositionCreateSchema.parse(create)).toEqual(create)
    expect(FinanceFiscalPositionCreateSchema.parse({ name: 'Empty', mappings: [] }).mappings).toEqual([])
    expect(() => FinanceFiscalPositionCreateSchema.parse({ name: '  ', mappings: [] })).toThrow()
    expect(() => FinanceFiscalPositionCreateSchema.parse({ ...create, auto_apply: true })).toThrow()
    expect(() => FinanceFiscalPositionCreateSchema.parse({ ...create, company_id: 1 })).toThrow()
    expect(() => FinanceFiscalPositionCreateSchema.parse({ name: 'Missing mappings' })).toThrow()

    expect(FinanceFiscalPositionPatchSchema.parse({ revision: 42, name: 'Renamed' })).toEqual({ revision: 42, name: 'Renamed' })
    expect(FinanceFiscalPositionPatchSchema.parse({ revision: 42, mappings: [] })).toEqual({ revision: 42, mappings: [] })
    expect(() => FinanceFiscalPositionPatchSchema.parse({ revision: 42 })).toThrow()
    expect(() => FinanceFiscalPositionPatchSchema.parse({ name: 'No rev' })).toThrow()
    expect(() => FinanceFiscalPositionPatchSchema.parse({ revision: 42, auto_apply: false })).toThrow()
    expect(() => FinanceFiscalPositionPatchSchema.parse({ revision: -1, name: 'Bad rev' })).toThrow()

    expect(FinanceFiscalPositionTransitionSchema.parse({ revision: 42 })).toEqual({ revision: 42 })
    expect(() => FinanceFiscalPositionTransitionSchema.parse({})).toThrow()
    expect(() => FinanceFiscalPositionTransitionSchema.parse({ revision: 42, active: false })).toThrow()
  })

  it('cover all documented error reasons and audit actions', () => {
    for (const reason of [
      'protected_position', 'shared_tax_mapping', 'position_in_use', 'invalid_tax_mapping',
      'purchase_nature_required', 'import_tax_mismatch', 'tax_setup_missing', 'fiscal_position_changed',
    ]) {
      expect(FinanceFiscalPositionErrorReasonSchema.parse(reason)).toBe(reason)
    }
    for (const reason of [
      'purchase_nature_required', 'import_tax_mismatch', 'tax_setup_missing',
      'fiscal_position_changed', 'invalid_tax_mapping',
    ]) {
      expect(FinanceActionBlockReasonSchema.parse(reason)).toBe(reason)
    }
    for (const action of [
      'fiscal_position_created', 'fiscal_position_changed', 'fiscal_position_archived', 'fiscal_position_unarchived',
    ]) {
      expect(FinanceAuditActionSchema.parse(action)).toBe(action)
    }
  })
})

describe('partner fiscal position override contracts', () => {
  const DETAIL = {
    id: 7,
    name: 'Global Vendor',
    vat: '',
    company_registry: '',
    street: '',
    city: 'London',
    state: null,
    country: { id: 231, name: 'United Kingdom' },
    is_company: true,
    customer: false,
    vendor: true,
    active: true,
    non_resident: true,
    fiscal_position_override: { id: 3, name: 'Manual' },
    effective_fiscal_position: { id: 3, name: 'Manual' },
  }

  it('parses detail override fields and accepts nullable fiscal_position_id on writes', () => {
    expect(FinancePartnerDetailSchema.parse(DETAIL)).toEqual(DETAIL)
    expect(FinancePartnerDetailSchema.parse({ ...DETAIL, fiscal_position_override: null, effective_fiscal_position: null }).fiscal_position_override).toBeNull()
    expect(FinancePartnerCreateSchema.parse({ name: 'Vendor', fiscal_position_id: 3 }).fiscal_position_id).toBe(3)
    expect(FinancePartnerCreateSchema.parse({ name: 'Vendor', fiscal_position_id: null }).fiscal_position_id).toBeNull()
    expect(FinancePartnerPatchSchema.parse({ fiscal_position_id: null })).toEqual({ fiscal_position_id: null })
    expect(() => FinancePartnerPatchSchema.parse({ fiscal_position_id: 0 })).toThrow()
  })
})

describe('purchase nature, division tax read and tax preview contracts', () => {
  it('accepts division on tax read while rejecting generic division writes', () => {
    const customsTax = {
      id: 99,
      name: '100% Customs VAT',
      type_tax_use: 'purchase' as const,
      amount_type: 'division' as const,
      amount: 100,
      price_include: true,
      price_include_editable: true,
      tax_account: { id: 10, name: '101060 Customs VAT' },
      active: true,
      used: false,
    }
    expect(FinanceTaxSchema.parse(customsTax)).toEqual(customsTax)
    expect(() => FinanceTaxCreateSchema.parse({
      name: 'Bad', type_tax_use: 'purchase', amount_type: 'division', amount: 100, tax_account_id: 10,
    })).toThrow()
    expect(() => FinanceTaxPatchSchema.parse({ amount_type: 'division' })).toThrow()
  })

  it('validates purchase_nature enum and invoice tax preview request/response', () => {
    for (const nature of ['goods', 'service', 'customs_vat']) {
      expect(FinancePurchaseNatureSchema.parse(nature)).toBe(nature)
    }
    expect(() => FinancePurchaseNatureSchema.parse('mixed')).toThrow()

    const bill = {
      move_type: 'in_invoice',
      partner_id: 7,
      lines: [{ name: 'Cloud hosting', price_unit: 1000, purchase_nature: 'service' }],
    }
    expect(FinanceInvoiceCreateSchema.parse(bill).lines[0].purchase_nature).toBe('service')

    const req = {
      invoice_id: 5,
      move_type: 'in_invoice',
      partner_id: 7,
      invoice_date: '2026-10-18',
      currency: 'SAR',
      lines: [{ price_unit: 1000, quantity: 1, purchase_nature: 'service' }],
    }
    expect(FinanceInvoiceTaxPreviewRequestSchema.parse(req)).toEqual(req)
    expect(() => FinanceInvoiceTaxPreviewRequestSchema.parse({ ...req, ref: 'nope' })).toThrow()
    expect(() => FinanceInvoiceTaxPreviewRequestSchema.parse({ ...req, lines: [{ quantity: 1 }] })).toThrow()

    const res = {
      fiscal_position: { id: 2, name: 'GCC / Foreign' },
      lines: [{ taxes: [{ id: 74, name: '15% RCM', withholding: null }], untaxed: 1000, tax: 0, total: 1000 }],
      currency: 'SAR',
      withholding: { mode: 'off', applicable: false, options: [], missing_line_indexes: [] },
    }
    expect(FinanceInvoiceTaxPreviewSchema.parse(res)).toEqual(res)
    expect(() => FinanceInvoiceTaxPreviewSchema.parse({ ...res, amount_total: 1000 })).toThrow()
  })
})
