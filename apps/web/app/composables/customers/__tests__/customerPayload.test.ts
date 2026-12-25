import { describe, expect, it } from 'vitest'
import type { Customer } from '@liwan/contracts'
import type { ImageUpload } from '@liwan/contracts'
import { customerCreateBody, customerHoldsIdentity, customerPatchBody, emptyIdentityDraft, identityDraftOf, type CustomerDraft } from '../customerPayload'

const customer: Customer = { id: 4, name: 'منى العتيبي', erased: false, phone: '+966500000001', email: 'mona@example.com', is_company: false, parent: null, owner: null, active: true, created_at: '2026-03-12T08:00:00Z', company: null, external_ref: null, legal_name: null, tax_number: null, commercial_registration: null, address: { street: null, street2: null, city: null, zip: null, country: null }, has_logo: false, properties: [] }
const draft: CustomerDraft = { name: customer.name, phone: customer.phone!, email: customer.email!, isCompany: false, canChoosePartyKind: false, parentId: null, ownerId: undefined, changedFields: {}, identity: null }

describe('customerCreateBody', () => {
  it('trims the name and leaves an empty phone, email and field set out', () => {
    expect(customerCreateBody({ ...draft, name: '  منى ', phone: ' ', email: '' }, false)).toEqual({ name: 'منى', is_company: false })
  })

  it('carries the phone, the changed custom fields and the party kind', () => {
    expect(customerCreateBody({ ...draft, isCompany: true, changedFields: { city: 'الرياض' } }, false)).toEqual({
      name: customer.name, phone: '+966500000001', email: 'mona@example.com', is_company: true, properties: { city: 'الرياض' },
    })
  })

  it('carries the chosen parent company', () => {
    expect(customerCreateBody({ ...draft, parentId: 2 }, false)).toHaveProperty('parent_id', 2)
    expect(customerCreateBody(draft, false)).not.toHaveProperty('parent_id')
  })

  it('leaves the responsible employee out while untouched, sends a chosen one and null for a cleared field', () => {
    expect(customerCreateBody(draft, false)).not.toHaveProperty('owner_id')
    expect(customerCreateBody({ ...draft, ownerId: 5 }, false)).toHaveProperty('owner_id', 5)
    expect(customerCreateBody({ ...draft, ownerId: null }, false)).toHaveProperty('owner_id', null)
  })

  it('repeats the create with create_new only after the user chose a new customer', () => {
    expect(customerCreateBody(draft, false)).not.toHaveProperty('create_new')
    expect(customerCreateBody(draft, true)).toHaveProperty('create_new', true)
  })
})

describe('customerPatchBody', () => {
  it('sends the responsible employee only when the user changed it, null to clear it', () => {
    const owned: Customer = { ...customer, owner: { id: 5, name: 'نورة الحربي', user_id: 5 } }
    expect(customerPatchBody(owned, draft)).toEqual({})
    expect(customerPatchBody(owned, { ...draft, ownerId: 6 })).toEqual({ owner_id: 6 })
    expect(customerPatchBody(owned, { ...draft, ownerId: null })).toEqual({ owner_id: null })
  })

  it('keeps an explicit null for an ownerless contact moved under a company', () => {
    expect(customerPatchBody(customer, { ...draft, parentId: 2 })).toEqual({ parent_id: 2 })
    expect(customerPatchBody(customer, { ...draft, parentId: 2, ownerId: null })).toEqual({ parent_id: 2, owner_id: null })
  })

  it('sends nothing while the draft matches the customer', () => {
    expect(customerPatchBody(customer, draft)).toEqual({})
  })

  it('sends only what changed and null for a cleared phone or email', () => {
    expect(customerPatchBody(customer, { ...draft, name: 'منى', phone: '', email: ' ' })).toEqual({ name: 'منى', phone: null, email: null })
    expect(customerPatchBody(customer, { ...draft, changedFields: { vip: true } })).toEqual({ properties: { vip: true } })
  })

  it('changes the parent, and clears it with null', () => {
    const contact: Customer = { ...customer, parent: { id: 2, name: 'مؤسسة النخيل' } }
    expect(customerPatchBody(contact, { ...draft, parentId: 2 })).toEqual({})
    expect(customerPatchBody(contact, { ...draft, parentId: 5 })).toEqual({ parent_id: 5 })
    expect(customerPatchBody(contact, { ...draft, parentId: null })).toEqual({ parent_id: null })
    expect(customerPatchBody(customer, { ...draft, parentId: 2 })).toEqual({ parent_id: 2 })
  })

  it('sends the party kind only when the form offered the choice', () => {
    expect(customerPatchBody(customer, { ...draft, isCompany: true })).toEqual({})
    expect(customerPatchBody(customer, { ...draft, isCompany: true, canChoosePartyKind: true })).toEqual({ is_company: true })
  })
})

const logo: ImageUpload = { name: 'logo.png', mimetype: 'image/png', data: 'AAAA' }
const company: Customer = {
  ...customer, is_company: true, external_ref: 'CUS-9', legal_name: 'شركة النخيل', tax_number: '3000', commercial_registration: '1010',
  address: { street: 'الملك فهد', street2: null, city: 'جدة', zip: '21442', country: { id: 191, name: 'السعودية' } }, has_logo: true,
}

describe('the identity of a commercial party', () => {
  it('sends only what was filled in on create, the address as one object and the logo as the file', () => {
    expect(customerCreateBody({ ...draft, identity: emptyIdentityDraft() }, false)).toEqual({ name: customer.name, phone: customer.phone, email: customer.email, is_company: false })
    const filled = { ...emptyIdentityDraft(), externalRef: ' CUS-9 ', taxNumber: '3000', street: ' الملك فهد ', zip: '', countryId: 191, logo: { kind: 'set' as const, image: logo } }
    expect(customerCreateBody({ ...draft, identity: filled }, false)).toMatchObject({
      external_ref: 'CUS-9', tax_number: '3000', address: { street: 'الملك فهد', country_id: 191 }, logo,
    })
    expect(customerCreateBody({ ...draft, identity: filled }, false)).not.toHaveProperty('legal_name')
  })

  it('sends nothing of the identity while the form does not offer it', () => {
    expect(customerCreateBody({ ...draft, identity: null }, false)).not.toHaveProperty('address')
    expect(customerPatchBody(company, { ...draft, name: company.name, identity: null })).toEqual({})
  })

  it('reads the saved identity into the form and sends nothing while it is untouched', () => {
    const saved = identityDraftOf(company)
    expect(saved).toMatchObject({ externalRef: 'CUS-9', legalName: 'شركة النخيل', street: 'الملك فهد', street2: '', countryId: 191, logo: { kind: 'keep' } })
    expect(customerPatchBody(company, { ...draft, name: company.name, identity: saved })).toEqual({})
  })

  it('sends a changed or emptied input, an address key only when it changed, and the logo change', () => {
    const saved = identityDraftOf(company)
    expect(customerPatchBody(company, { ...draft, name: company.name, identity: { ...saved, legalName: ' ', city: 'الرياض', countryId: null } })).toEqual({
      legal_name: null, address: { city: 'الرياض', country_id: null },
    })
    expect(customerPatchBody(company, { ...draft, name: company.name, identity: { ...saved, logo: { kind: 'remove' } } })).toEqual({ logo: null })
    expect(customerPatchBody(company, { ...draft, name: company.name, identity: { ...saved, logo: { kind: 'set', image: logo } } })).toEqual({ logo })
  })
})

describe('customerHoldsIdentity', () => {
  it('is false for no customer and for one with no identity value', () => {
    expect(customerHoldsIdentity(null)).toBe(false)
    expect(customerHoldsIdentity(customer)).toBe(false)
  })

  it('is true for any one identity value', () => {
    const address = customer.address
    for (const held of [
      { external_ref: 'A' }, { legal_name: 'A' }, { tax_number: '1' }, { commercial_registration: '1' }, { has_logo: true },
      { address: { ...address, street: 's' } }, { address: { ...address, street2: 's' } }, { address: { ...address, city: 'c' } },
      { address: { ...address, zip: '1' } }, { address: { ...address, country: { id: 1, name: 'x' } } },
    ]) expect(customerHoldsIdentity({ ...customer, ...held })).toBe(true)
  })

  it('sends every cleared value as null together with the parent', () => {
    const held: Customer = { ...company, parent: null }
    const cleared = { ...identityDraftOf(held), externalRef: '', legalName: '', taxNumber: '', commercialRegistration: '', street: '', street2: '', city: '', zip: '', countryId: null, logo: { kind: 'remove' as const } }
    expect(customerPatchBody(held, { ...draft, name: held.name, parentId: 2, identity: cleared })).toEqual({
      parent_id: 2, external_ref: null, legal_name: null, tax_number: null, commercial_registration: null,
      address: { street: null, city: null, zip: null, country_id: null }, logo: null,
    })
  })
})
