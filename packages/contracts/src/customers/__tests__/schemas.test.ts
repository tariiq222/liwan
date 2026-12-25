import { describe, expect, it } from 'vitest'
import {
  CustomerAlreadyLinkedErrorSchema,
  CustomerCandidateListSchema,
  CustomerLinkConflictErrorSchema,
  CustomerLinkSchema,
  CustomerPickListSchema,
  CustomerConflictDetailsSchema,
  CustomerCountryListSchema,
  CustomerCreateSchema,
  CustomerFieldRemovalDetailsSchema,
  CustomerListSchema,
  CustomerOwnerFilterSchema,
  CustomerPatchSchema,
  CustomerSchema,
  CustomerSettingsPatchSchema,
  CustomerSettingsSchema,
} from '../index'
import { IMAGE_UPLOAD_LIMITS } from '../../common/imageUpload'

const CUSTOMER = {
  id: 7, name: 'Mother', erased: false, phone: '+966501234567', email: null, is_company: false,
  parent: { id: 3, name: 'Trading house' }, owner: { id: 9, name: 'Sara', user_id: 9 }, active: true,
  created_at: '2026-12-25T09:00:00Z', company: null,
  external_ref: 'C-001', legal_name: 'Mother Trading LLC', tax_number: '300000000000003', commercial_registration: null,
  address: { street: 'King Fahd Rd', street2: null, city: 'Riyadh', zip: null, country: { id: 194, name: 'Saudi Arabia' } },
  has_logo: true,
  properties: [{ key: 'tier', label: 'Tier', type: 'selection', options: [{ key: 'gold', label: 'Gold' }], value: 'gold' }],
}
const CANDIDATE = { id: 7, name: 'Mother', phone_last4: '4567' }

describe('CustomerSchema', () => {
  it('accepts exactly the serializer fields', () => {
    expect(CustomerSchema.parse(CUSTOMER)).toEqual(CUSTOMER)
    expect(Object.keys(CustomerSchema.shape).sort()).toEqual(
      [
        'active', 'address', 'commercial_registration', 'company', 'created_at', 'email', 'erased', 'external_ref',
        'has_logo', 'id', 'is_company', 'legal_name', 'name', 'owner', 'parent', 'phone', 'properties', 'tax_number',
      ],
    )
    expect(() => CustomerSchema.parse({ ...CUSTOMER, properties: [{ key: 'tier', label: 'Tier', type: 'selection', value: 'gold' }] })).toThrow()
    expect(() => CustomerSchema.parse({ ...CUSTOMER, vat: '1' })).toThrow()
  })

  it('marks an erased customer with a boolean and requires it', () => {
    expect(CustomerSchema.parse({ ...CUSTOMER, erased: true }).erased).toBe(true)
    const { erased: _erased, ...withoutFlag } = CUSTOMER
    expect(() => CustomerSchema.parse(withoutFlag)).toThrow()
  })

  it('takes a branch company, no phone, and refuses a phone that is not E.164', () => {
    expect(CustomerSchema.parse({ ...CUSTOMER, phone: null, company: { id: 2, name: 'Branch A' } }).company).toEqual({ id: 2, name: 'Branch A' })
    expect(() => CustomerSchema.parse({ ...CUSTOMER, phone: '0501234567' })).toThrow()
    expect(() => CustomerSchema.parse({ ...CUSTOMER, parent: { id: 3 } })).toThrow()
  })

  it('names its owner by user id, or nobody, and its creation in UTC', () => {
    expect(CustomerSchema.parse({ ...CUSTOMER, owner: null }).owner).toBeNull()
    expect(() => CustomerSchema.parse({ ...CUSTOMER, owner: { id: 9, name: 'Sara' } })).toThrow()
    expect(() => CustomerSchema.parse({ ...CUSTOMER, created_at: '2026-12-25 09:00:00' })).toThrow()
    expect(CustomerOwnerFilterSchema.parse(9)).toBe(9)
    expect(CustomerOwnerFilterSchema.parse('none')).toBe('none')
    expect(() => CustomerOwnerFilterSchema.parse('me')).toThrow()
  })

  it('wraps customers in a list envelope', () => {
    expect(CustomerListSchema.parse({ items: [CUSTOMER], total: 1 }).total).toBe(1)
    expect(() => CustomerListSchema.parse({ items: [], total: -1 })).toThrow()
  })
})

describe('CustomerCandidateSchema', () => {
  it('carries the name and the last four digits only', () => {
    expect(CustomerCandidateListSchema.parse({ items: [CANDIDATE], total: 1 }).items[0]).toEqual(CANDIDATE)
    expect(CustomerCandidateListSchema.parse({ items: [{ ...CANDIDATE, phone_last4: null }], total: 1 }).total).toBe(1)
    expect(() => CustomerCandidateListSchema.parse({ items: [{ ...CANDIDATE, phone: '+966501234567' }], total: 1 })).toThrow()
    expect(() => CustomerCandidateListSchema.parse({ items: [{ ...CANDIDATE, phone_last4: '45' }], total: 1 })).toThrow()
  })

  it('is the details of a conflict, which names at least one candidate', () => {
    expect(CustomerConflictDetailsSchema.parse({ candidates: [CANDIDATE] }).candidates).toHaveLength(1)
    expect(() => CustomerConflictDetailsSchema.parse({ candidates: [] })).toThrow()
  })
})

describe('customer writes', () => {
  it('requires a name on create and something to change on a patch', () => {
    expect(CustomerCreateSchema.parse({ name: 'Son', phone: '0501234567', create_new: true }).create_new).toBe(true)
    expect(() => CustomerCreateSchema.parse({ phone: '0501234567' })).toThrow()
    expect(() => CustomerCreateSchema.parse({ name: 'Son', company_id: 2 })).toThrow()
    expect(CustomerPatchSchema.parse({ phone: null })).toEqual({ phone: null })
    expect(() => CustomerPatchSchema.parse({})).toThrow()
    expect(() => CustomerPatchSchema.parse({ create_new: true })).toThrow()
  })

  it('sets the owner by user id, and null clears it', () => {
    expect(CustomerCreateSchema.parse({ name: 'Son', owner_id: 9 }).owner_id).toBe(9)
    expect(CustomerPatchSchema.parse({ owner_id: null })).toEqual({ owner_id: null })
    expect(() => CustomerPatchSchema.parse({ owner_id: 0 })).toThrow()
  })

  it('takes the documents of a commercial party, bounded, and null clears one', () => {
    const logo = { name: 'logo.png', mimetype: 'image/png', data: 'iVBORw0K' }
    const body = {
      name: 'Acme', external_ref: 'C-1', legal_name: 'Acme LLC', tax_number: '3', commercial_registration: '1',
      address: { city: 'Riyadh', country_id: 194 }, logo,
    }
    expect(CustomerCreateSchema.parse(body)).toEqual(body)
    expect(CustomerPatchSchema.parse({ logo: null, address: { country_id: null } })).toEqual({ logo: null, address: { country_id: null } })
    expect(() => CustomerPatchSchema.parse({ external_ref: 'x'.repeat(65) })).toThrow()
    expect(() => CustomerPatchSchema.parse({ address: { state: 'Riyadh' } })).toThrow()
    expect(() => CustomerPatchSchema.parse({ address: { street: 'x'.repeat(129) } })).toThrow()
    expect(() => CustomerPatchSchema.parse({ logo: { ...logo, mimetype: 'image/gif' } })).toThrow()
    expect(() => CustomerPatchSchema.parse({ logo: { ...logo, data: 'A'.repeat(IMAGE_UPLOAD_LIMITS.data + 1) } })).toThrow()
    expect(() => CustomerSchema.parse({ ...CUSTOMER, address: { ...CUSTOMER.address, state: null } })).toThrow()
  })

  it('sets only the customer fields it names, and null clears one', () => {
    expect(CustomerCreateSchema.parse({ name: 'Son', properties: { tier: 'gold' } }).properties).toEqual({ tier: 'gold' })
    expect(CustomerPatchSchema.parse({ properties: { tier: null } })).toEqual({ properties: { tier: null } })
    expect(() => CustomerPatchSchema.parse({ properties: { tier: { key: 'gold' } } })).toThrow()
  })
})

describe('CustomerSettingsSchema', () => {
  const FIELD = { key: 'tier', label: 'Tier', type: 'selection', options: [{ key: 'gold', label: 'Gold' }] }
  const settings = {
    sharing: 'establishment', party_kinds: 'both', auto_link_single_match: false, phone_country: null, fields: [FIELD],
    field_limits: { max_properties: 50, max_options: 100, max_label: 64 }, can_manage: true, revision: 1,
  }

  it('reads every setting, the customer fields, whether the session may change them and the revision', () => {
    expect(CustomerSettingsSchema.parse(settings)).toEqual(settings)
    expect(CustomerSettingsSchema.parse({ ...settings, phone_country: { id: 2, code: 'AE', name: 'United Arab Emirates' } }).phone_country?.code).toBe('AE')
    expect(CustomerSettingsSchema.parse({ ...settings, can_manage: false, fields: [] }).can_manage).toBe(false)
    expect(() => CustomerSettingsSchema.parse({ ...settings, sharing: 'group' })).toThrow()
    expect(() => CustomerSettingsSchema.parse({ ...settings, party_kinds: 'vendors' })).toThrow()
    expect(() => CustomerSettingsSchema.parse({ ...settings, revision: 0 })).toThrow()
    expect(() => CustomerSettingsSchema.parse({ ...settings, fields: [{ ...FIELD, options: [] }] })).toThrow()
  })

  it('patches with the revision read and at least one setting', () => {
    expect(CustomerSettingsPatchSchema.parse({ sharing: 'branch', revision: 2 }).sharing).toBe('branch')
    expect(CustomerSettingsPatchSchema.parse({ party_kinds: 'companies', revision: 2 }).party_kinds).toBe('companies')
    expect(CustomerSettingsPatchSchema.parse({ phone_country_id: null, revision: 2 }).phone_country_id).toBeNull()
    expect(CustomerSettingsPatchSchema.parse({ auto_link_single_match: true, revision: 2 }).auto_link_single_match).toBe(true)
    expect(() => CustomerSettingsPatchSchema.parse({ auto_link_single_match: 'yes', revision: 2 })).toThrow()
    expect(() => CustomerSettingsSchema.parse({ ...settings, auto_link_single_match: undefined })).toThrow()
    expect(() => CustomerSettingsPatchSchema.parse({ revision: 2 })).toThrow()
    expect(() => CustomerSettingsPatchSchema.parse({ sharing: 'branch' })).toThrow()
    expect(() => CustomerSettingsPatchSchema.parse({ sharing: 'branch', revision: 2, extra: 1 })).toThrow()
  })

  it('sends the whole field definition, a new field without a key, and confirms a removal only with fields', () => {
    const patch = { fields: [FIELD, { label: 'Note', type: 'char' }], revision: 2 }
    expect(CustomerSettingsPatchSchema.parse(patch).fields).toHaveLength(2)
    expect(CustomerSettingsPatchSchema.parse({ fields: [], confirm_field_removal: true, revision: 2 }).confirm_field_removal).toBe(true)
    expect(() => CustomerSettingsPatchSchema.parse({ confirm_field_removal: true, revision: 2 })).toThrow()
    expect(() => CustomerSettingsPatchSchema.parse({ fields: [], confirm_field_removal: false, revision: 2 })).toThrow()
  })

  it('lists the countries a phone can be read in', () => {
    const countries = { items: [{ id: 2, code: 'AE', name: 'United Arab Emirates' }], total: 1 }
    expect(CustomerCountryListSchema.parse(countries)).toEqual(countries)
    expect(() => CustomerCountryListSchema.parse({ items: [{ id: 2, code: 'ARE', name: 'United Arab Emirates' }], total: 1 })).toThrow()
  })

  it('names each removed field and each removed option that customers still hold, with their count', () => {
    const field = { key: 'tier', label: 'Tier', count: 3 }
    const option = { field_key: 'segment', field_label: 'Segment', key: 'gold', label: 'Gold', count: 2 }
    expect(CustomerFieldRemovalDetailsSchema.parse({ fields: [field], options: [] })).toEqual({ fields: [field], options: [] })
    expect(CustomerFieldRemovalDetailsSchema.parse({ fields: [], options: [option] }).options[0]?.count).toBe(2)
    expect(() => CustomerFieldRemovalDetailsSchema.parse({ fields: [], options: [] })).toThrow()
    expect(() => CustomerFieldRemovalDetailsSchema.parse({ fields: [field] })).toThrow()
    expect(() => CustomerFieldRemovalDetailsSchema.parse({ fields: [{ ...field, count: 0 }], options: [] })).toThrow()
    expect(() => CustomerFieldRemovalDetailsSchema.parse({ fields: [], options: [{ ...option, field_label: '' }] })).toThrow()
  })
})

describe('CustomerPickListSchema', () => {
  it('carries the name, the kind and the last four digits of the phone, nothing else', () => {
    const pick = { id: 5, name: 'Acme', is_company: true, phone_last4: '4567' }
    expect(CustomerPickListSchema.parse({ items: [pick, { ...pick, id: 6, phone_last4: null }], total: 2 }).items[0]).toEqual(pick)
    expect(() => CustomerPickListSchema.parse({ items: [{ ...pick, phone: '+966501234567' }], total: 1 })).toThrow()
    expect(() => CustomerPickListSchema.parse({ items: [{ id: 5, name: 'Acme', phone_last4: null }], total: 1 })).toThrow()
    expect(() => CustomerPickListSchema.parse({ items: [{ ...pick, phone_last4: '45' }], total: 1 })).toThrow()
  })
})

describe('linking a record to a customer', () => {
  it('takes a customer, a new one, or neither, never both', () => {
    expect(CustomerLinkSchema.parse({})).toEqual({})
    expect(CustomerLinkSchema.parse({ customer_id: 7 }).customer_id).toBe(7)
    expect(CustomerLinkSchema.parse({ create_new: true }).create_new).toBe(true)
    expect(CustomerLinkSchema.parse({ customer_id: 7, create_new: false }).customer_id).toBe(7)
    expect(() => CustomerLinkSchema.parse({ customer_id: 7, create_new: true })).toThrow()
    expect(() => CustomerLinkSchema.parse({ customer_id: 0 })).toThrow()
    expect(() => CustomerLinkSchema.parse({ company_id: 1 })).toThrow()
  })

  it('reads the 409 conflict with its candidates and the 409 already_linked', () => {
    const conflict = { code: 'conflict', message: 'customers share the phone', details: { candidates: [CANDIDATE] } }
    expect(CustomerLinkConflictErrorSchema.parse(conflict).details.candidates).toHaveLength(1)
    expect(() => CustomerLinkConflictErrorSchema.parse({ ...conflict, details: { candidates: [] } })).toThrow()
    expect(() => CustomerLinkConflictErrorSchema.parse({ code: 'conflict', message: 'the opportunity is closed' })).toThrow()
    expect(CustomerAlreadyLinkedErrorSchema.parse({ code: 'already_linked', message: 'linked' }).code).toBe('already_linked')
    expect(() => CustomerAlreadyLinkedErrorSchema.parse({ code: 'conflict', message: 'x' })).toThrow()
  })
})
