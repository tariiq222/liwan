import type { Customer, CustomerCreate, CustomerPatch, CustomFieldValues } from '@liwan/contracts'
import type { ImageChange } from '@/composables/imageUpload'

/** The identity inputs of a commercial party; a country is its id, null for none. */
export interface CustomerIdentityDraft {
  externalRef: string
  legalName: string
  taxNumber: string
  commercialRegistration: string
  street: string
  street2: string
  city: string
  zip: string
  countryId: number | null
  logo: ImageChange
}

export const emptyIdentityDraft = (): CustomerIdentityDraft => ({
  externalRef: '', legalName: '', taxNumber: '', commercialRegistration: '', street: '', street2: '', city: '', zip: '', countryId: null, logo: { kind: 'keep' },
})

/**
 * Whether a saved customer holds any identity value (a reference, legal name, tax number, registration, any address part or a
 * logo). The API refuses to make such a party a contact unless the same request clears them all, so the form keeps the
 * identity section open for it while a parent is chosen.
 */
export function customerHoldsIdentity(customer: Customer | null | undefined): boolean {
  if (!customer) return false
  const { street, street2, city, zip, country } = customer.address
  return customer.has_logo || [customer.external_ref, customer.legal_name, customer.tax_number, customer.commercial_registration, street, street2, city, zip].some(Boolean) || country !== null
}

/** The identity of a saved customer as the form holds it. */
export function identityDraftOf(customer: Customer | null | undefined): CustomerIdentityDraft {
  if (!customer) return emptyIdentityDraft()
  return {
    externalRef: customer.external_ref ?? '', legalName: customer.legal_name ?? '', taxNumber: customer.tax_number ?? '',
    commercialRegistration: customer.commercial_registration ?? '',
    street: customer.address.street ?? '', street2: customer.address.street2 ?? '', city: customer.address.city ?? '', zip: customer.address.zip ?? '',
    countryId: customer.address.country?.id ?? null, logo: { kind: 'keep' },
  }
}


/** What the customer form holds: the typed identity and the custom field values it changed. */
export interface CustomerDraft {
  name: string
  phone: string
  email: string
  isCompany: boolean
  /** Whether the person/company choice is on the form; without it the party kind is never part of an edit. */
  canChoosePartyKind: boolean
  /** The company the customer belongs to, or null for none. */
  parentId: number | null
  /** The responsible employee the user chose, null for an explicitly cleared field, or undefined while there is nothing to send. */
  ownerId: number | null | undefined
  changedFields: CustomFieldValues
  /** The identity inputs, or null while the form does not offer them (a contact, which has a parent): they are then never sent. */
  identity: CustomerIdentityDraft | null
}

const trimmed = (value: string) => value.trim() || null

type IdentityBody = Pick<CustomerPatch, 'external_ref' | 'legal_name' | 'tax_number' | 'commercial_registration' | 'address' | 'logo'>

const ADDRESS_KEYS = ['street', 'street2', 'city', 'zip'] as const

/** The identity of a new customer: only what was filled in. */
function identityCreate(identity: CustomerIdentityDraft): IdentityBody {
  const body: IdentityBody = {}
  const text = { external_ref: trimmed(identity.externalRef), legal_name: trimmed(identity.legalName), tax_number: trimmed(identity.taxNumber), commercial_registration: trimmed(identity.commercialRegistration) }
  for (const [key, value] of Object.entries(text)) if (value) body[key as keyof typeof text] = value
  const address: NonNullable<IdentityBody['address']> = {}
  for (const key of ADDRESS_KEYS) { const value = trimmed(identity[key]); if (value) address[key] = value }
  if (identity.countryId !== null) address.country_id = identity.countryId
  if (Object.keys(address).length) body.address = address
  if (identity.logo.kind === 'set') body.logo = identity.logo.image
  return body
}

/** The identity keys of an edit: only what differs from the saved customer; an emptied input is sent as null. */
function identityPatch(customer: Customer, identity: CustomerIdentityDraft): IdentityBody {
  const body: IdentityBody = {}
  if (trimmed(identity.externalRef) !== customer.external_ref) body.external_ref = trimmed(identity.externalRef)
  if (trimmed(identity.legalName) !== customer.legal_name) body.legal_name = trimmed(identity.legalName)
  if (trimmed(identity.taxNumber) !== customer.tax_number) body.tax_number = trimmed(identity.taxNumber)
  if (trimmed(identity.commercialRegistration) !== customer.commercial_registration) body.commercial_registration = trimmed(identity.commercialRegistration)
  const address: NonNullable<IdentityBody['address']> = {}
  for (const key of ADDRESS_KEYS) if (trimmed(identity[key]) !== customer.address[key]) address[key] = trimmed(identity[key])
  if (identity.countryId !== (customer.address.country?.id ?? null)) address.country_id = identity.countryId
  if (Object.keys(address).length) body.address = address
  if (identity.logo.kind === 'set') body.logo = identity.logo.image
  if (identity.logo.kind === 'remove') body.logo = null
  return body
}

/** The create body: an empty phone or email is left out, and `create_new` only after the user chose to. */
export function customerCreateBody(draft: CustomerDraft, createNew: boolean): CustomerCreate {
  const phone = trimmed(draft.phone)
  const email = trimmed(draft.email)
  return {
    name: draft.name.trim(),
    ...(phone ? { phone } : {}),
    ...(email ? { email } : {}),
    is_company: draft.isCompany,
    ...(draft.parentId !== null ? { parent_id: draft.parentId } : {}),
    ...(draft.ownerId !== undefined ? { owner_id: draft.ownerId } : {}),
    ...(Object.keys(draft.changedFields).length ? { properties: draft.changedFields } : {}),
    ...(draft.identity ? identityCreate(draft.identity) : {}),
    ...(createNew ? { create_new: true as const } : {}),
  }
}

/** The edit body: only what differs from the saved customer; an emptied phone or email is sent as null. */
export function customerPatchBody(customer: Customer, draft: CustomerDraft): CustomerPatch {
  const patch: CustomerPatch = {}
  if (draft.name.trim() !== customer.name) patch.name = draft.name.trim()
  if (trimmed(draft.phone) !== customer.phone) patch.phone = trimmed(draft.phone)
  if (trimmed(draft.email) !== customer.email) patch.email = trimmed(draft.email)
  if (draft.canChoosePartyKind && draft.isCompany !== customer.is_company) patch.is_company = draft.isCompany
  if (draft.parentId !== (customer.parent?.id ?? null)) patch.parent_id = draft.parentId
  if (draft.ownerId !== undefined) patch.owner_id = draft.ownerId
  if (Object.keys(draft.changedFields).length) patch.properties = draft.changedFields
  if (draft.identity) Object.assign(patch, identityPatch(customer, draft.identity))
  return patch
}
