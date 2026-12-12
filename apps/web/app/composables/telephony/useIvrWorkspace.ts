import { computed, ref, type Ref } from 'vue'
import { TelephonyIvrWriteSchema, type TelephonyIvr, type TelephonyIvrWrite, type TelephonyIvrActivate, type TelephonyIvrConfig } from '@liwan/contracts'
import { ivrStructureError } from './ivrRouting'
import { ApiError } from '../useApi'
import { useSettingsForm } from '../settings/useSettingsForm'

interface IvrWorkspaceOptions {
  source: () => TelephonyIvr
  writable: Ref<boolean>
  persist: (body: TelephonyIvrWrite) => Promise<TelephonyIvr>
  publish: (body: TelephonyIvrActivate) => Promise<TelephonyIvr>
  adopt: (value: TelephonyIvr) => void
  reload: () => Promise<TelephonyIvr>
}
/** Keeps the saved draft, active routing and local edits distinct; activation never publishes unreviewed local edits. */
export function useIvrWorkspace(options: IvrWorkspaceOptions) {
  const { t } = useI18n()
  const activating = ref(false)
  const activationError = ref('')
  const activationConflict = ref(false)
  const denied = ref(false)
  const form = useSettingsForm<TelephonyIvr, TelephonyIvrConfig>({
    source: options.source,
    read: source => source.draft,
    save: async (draft, source) => {
      const structureError = ivrStructureError(draft)
      if (structureError) throw new ApiError(422, 'invalid', t(`telephony.ivr.graphError.${structureError}`))
      const parsed = TelephonyIvrWriteSchema.safeParse({ revision: source.revision, draft })
      if (!parsed.success) throw new ApiError(422, 'invalid', t('telephony.ivr.invalid'))
      try {
        const saved = await options.persist(parsed.data)
        options.adopt(saved)
        activationError.value = ''
        return saved
      } catch (error) {
        if (error instanceof ApiError && error.status === 403) denied.value = true
        throw error
      }
    },
    reload: options.reload,
  })
  const state = computed(() => ({ ...form.state.value, conflict: form.state.value.conflict || activationConflict.value }))
  const locked = computed(() => !options.writable.value || denied.value || state.value.saving || state.value.reloading || state.value.conflict || activating.value)
  const valid = computed(() => TelephonyIvrWriteSchema.safeParse({ revision: options.source().revision, draft: form.draft.value }).success)
  const canActivate = computed(() => valid.value && !locked.value && !state.value.dirty && (options.source().pending || JSON.stringify(options.source().draft) !== JSON.stringify(options.source().active)))
  async function save() { if (!locked.value) await form.save() }
  async function reload() {
    await form.reload()
    if (!form.state.value.reloadFailed) { activationConflict.value = false; activationError.value = '' }
  }
  async function activate() {
    if (!canActivate.value) return
    activating.value = true
    activationError.value = ''
    try { options.adopt(await options.publish({ revision: options.source().revision })) }
    catch (error) {
      activationError.value = error instanceof ApiError ? error.message : t('errors.generic')
      activationConflict.value = error instanceof ApiError && error.status === 409 && error.code === 'conflict'
      if (error instanceof ApiError && error.status === 403) denied.value = true
    } finally { activating.value = false }
  }
  return { draft: form.draft, valid, state, locked, denied, canActivate, activating, activationError, save, reload, activate, revert: form.revert }
}
