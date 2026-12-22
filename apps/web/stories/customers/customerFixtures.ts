import type { Customer, CustomerSettings } from '@liwan/contracts'

// The wire shapes the customers stories share: phones are E.164, and a customer carries the tenant's fields with its values.
export const settings: CustomerSettings = {
  sharing: 'branch',
  party_kinds: 'both',
  auto_link_single_match: false,
  phone_country: { id: 191, code: 'SA', name: 'المملكة العربية السعودية' },
  fields: [
    { key: 'city', label: 'المدينة', type: 'char' },
    { key: 'vip', label: 'عميل مميز', type: 'boolean' },
    { key: 'tier', label: 'الفئة', type: 'selection', options: [{ key: 'gold', label: 'ذهبية' }, { key: 'silver', label: 'فضية' }] },
  ],
  field_limits: { max_properties: 20, max_options: 50, max_label: 100 },
  can_manage: true,
  revision: 3,
}

const noIdentity = { external_ref: null, legal_name: null, tax_number: null, commercial_registration: null, address: { street: null, street2: null, city: null, zip: null, country: null }, has_logo: false } as const

export const customers: Customer[] = [
  { id: 1, name: 'منى العتيبي', erased: false, phone: '+966500000001', email: 'mona@example.com', is_company: false, parent: null, active: true, company: { id: 1, name: 'فرع الرياض' }, ...noIdentity, properties: [{ key: 'city', label: 'المدينة', type: 'char', value: 'الرياض' }] },
  { id: 2, name: 'مؤسسة النخيل للتجارة', erased: false, phone: '+966500000002', email: null, is_company: true, parent: null, active: true, company: null, external_ref: 'CUS-0002', legal_name: 'شركة النخيل للتجارة المحدودة', tax_number: '300000000000003', commercial_registration: '1010000002', address: { street: 'طريق الملك فهد', street2: 'مبنى 4', city: 'جدة', zip: '21442', country: { id: 191, name: 'المملكة العربية السعودية' } }, has_logo: true, properties: [] },
  { id: 3, name: 'سارة الحربي', erased: false, phone: null, email: 'sara@example.com', is_company: false, parent: { id: 2, name: 'مؤسسة النخيل للتجارة' }, active: false, company: { id: 1, name: 'فرع الرياض' }, ...noIdentity, properties: [] },
]
