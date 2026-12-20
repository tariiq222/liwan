import type { CatalogRelease } from '@liwan/commercial-contracts'
import type { ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { dealRefusal, draftTerms, FIELD_LABEL, type ChangeBase, type DealDraft, type DealFormField, type DealRefusal } from '../utils/vendorAgreements'

/**
 * The state every deal form shares (a new customer, an existing one, an open draft): the typed draft, the terms it stands for, and every message at its
 * field, whether the form found it or the control plane answered it. `own` adds the messages of the fields the page draws beside the deal's.
 */
export function useDealForm(input: { initial: DealDraft; release: () => CatalogRelease | undefined; base: () => ChangeBase | null; own?: () => Partial<Record<DealFormField, string>>; ownFields?: readonly DealFormField[] }) {
  const { t } = useI18n()
  const draft = reactive<DealDraft>(structuredClone(input.initial))
  const saved = ref(JSON.stringify(input.initial))
  const attempted = ref(false)
  const refusal = ref<DealRefusal | null>(null)
  const result = computed(() => draftTerms(draft, input.release(), input.base()))
  const refusalText = computed(() => (refusal.value ? t(refusal.value.key, refusal.value.params) : ''))
  // A field this page does not draw (the administrator's address of an existing customer) keeps its refusal in the alert.
  const refusedField = computed(() => {
    const field = refusal.value?.field
    if (!field) return undefined
    return ['name', 'admin_name', 'admin_login', 'slug'].includes(field) && !input.ownFields?.includes(field) ? undefined : field
  })
  const errors = computed<Partial<Record<DealFormField, string>>>(() => {
    const found: Partial<Record<DealFormField, string>> = { ...input.own?.() }
    for (const [field, key] of Object.entries(result.value.errors)) found[field as DealFormField] = t(key)
    if (refusedField.value) found[refusedField.value] ??= refusalText.value
    return found
  })
  // The list names each field, as its message stands away from it.
  const summary = computed<ErrorSummaryItem[]>(() => (attempted.value ? Object.entries(errors.value).map(([field, message]) => ({ field, message: `${t(FIELD_LABEL[field as DealFormField])}: ${message}` })) : []))
  const dirty = computed(() => JSON.stringify(draft) !== saved.value)
  // An answer about a field is about the value it was sent with: it goes as soon as the deal is edited. A conflict stays until the newer version is loaded.
  watch(draft, () => { if (refusal.value && !refusal.value.movedOn) refusal.value = null })
  return {
    draft, attempted, refusal, refusalText, errors, summary, dirty,
    terms: computed(() => result.value.terms),
    alert: computed(() => (refusal.value && !refusedField.value ? refusalText.value : null)),
    valid: () => Object.keys(errors.value).length === 0 && result.value.terms !== null,
    /** A refused request shows at its field and in the list at once, whichever button sent it. */
    refuse: (cause: unknown) => { refusal.value = dealRefusal(cause); attempted.value = true },
    /** The stored deal the form is compared with; with `replace` the fields take its values too. */
    rebase: (stored: DealDraft, replace: boolean) => { saved.value = JSON.stringify(stored); if (replace) { Object.assign(draft, structuredClone(stored)); attempted.value = false } refusal.value = null },
  }
}
