<script setup lang="ts">
/*
 * One card of a settings page (DESIGN.md §6): the panel card with a stable anchor `id` and its content as rows (`.liwan-setting-rows`):
 * a decision is a `SharedSettingRow`, and data-entry fields sit in a block `<div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">`
 * of vertical `UFormField`s in equal cells (label, then control; a text field's hint is its placeholder, a hint that cannot be one is a help button in the label's hint slot; one, two, three, then four columns as the card widens), one block per card; a switch that gates one field is a cell followed by that field; a switch with no dependent field, and file pickers, are `SharedSettingRow` rows. Inside a settings page the card has no footer of its own: it registers with the page's
 * `useSettingsSave` registry and the page's one `SharedSettingsSaveBar` saves and reverts every edited card, so the card
 * shows its saved or unsaved state. Outside a settings page, and for an action card with its own `saveLabel`
 * (applying a preset, which needs its own confirm), the card keeps its footer of «Revert» and «Save changes».
 * A viewer who may not edit sees the same fields disabled, a «View only» badge and no footer. A failed save shows inside
 * the card; a 409 locks the card until the manager reloads the current values, so a stale draft never overwrites a change
 * made elsewhere. The state comes from the page's form composable; the card only draws it. When a save fails, the card
 * moves focus to its first `aria-invalid` control once the DOM has updated (`focusFirstInvalidControl`), which makes
 * the screen reader read that field's error; a request failure marks no control invalid, so the card's failure alert takes
 * focus instead and focus never falls to the body. The page bar's «save all» asks only the first failing card to do so.
 * UForm's own submit loading is off: it would disable every field for a tick, so the control could not take focus.
 */
import { nextTick, reactive, useTemplateRef, watch, watchEffect } from 'vue'
import { focusFirstInvalidControl, useSettingsSaveRegistry, type SettingsSaveEntry } from '../../../composables/useSettingsSave'

const props = withDefaults(defineProps<{
  id: string
  title: string
  description?: string
  canEdit: boolean
  dirty?: boolean
  /** True when the card displays system defaults that have not been explicitly saved yet. */
  defaultPending?: boolean
  saving?: boolean
  reloading?: boolean
  conflict?: boolean
  /** The failure message of the last save, empty when it succeeded. */
  message?: string
  reloadFailed?: boolean
  /** The card's own button label: an action card that keeps its footer and its own confirm. */
  saveLabel?: string
  /**
   * The card's save (`@save`), a prop rather than an event so the page bar can await it: the cards of one settings
   * object share a revision, so the bar saves them one after another, each with the revision the previous save returned.
   */
  onSave?: () => unknown
}>(), { dirty: false, defaultPending: false, saving: false, reloading: false, conflict: false, message: '', reloadFailed: false })
const emit = defineEmits<{ revert: []; reload: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const busy = computed(() => !hydrated.value || props.saving || props.reloading)
// Resolves once the card's save handler returned and its `saving` state settled, so the next card starts afterwards.
// The card's own submit (Enter in a field, or its footer button) then moves focus to the failure; the page bar saves
// without it and focuses only the first failing card, after revealing it.
const registry = useSettingsSaveRegistry()
const form = useTemplateRef<{ $el: ParentNode }>('form')
const failure = useTemplateRef<{ $el: unknown }>('failure')
async function save() {
  await props.onSave?.()
  if (props.saving) {
    await new Promise<void>((done) => {
      const stop = watch(() => props.saving, (saving) => {
        if (saving) return
        stop()
        done()
      })
    })
  }
  // The failure message and the field errors reach the DOM on the next render, so the control exists only after it.
  await nextTick()
}
async function submit() {
  await save()
  if (props.message) focusFailure()
}
function focusFailure(): boolean {
  if (focusFirstInvalidControl(form.value?.$el)) return true
  // A request failure marks no control invalid: the failure alert itself takes focus, so it is announced and in view.
  const alert = failure.value?.$el as HTMLElement | undefined
  if (typeof alert?.focus !== 'function') return false
  alert.focus({ preventScroll: true })
  alert.scrollIntoView({ block: 'center' })
  return true
}
// An action card with its own label owns its button and confirm, so it keeps its footer even inside a settings page.
const managed = Boolean(registry) && !props.saveLabel
const showingDefault = computed(() => props.canEdit && props.defaultPending && !props.dirty && !props.saving && !props.reloading && !props.conflict && !props.message && !props.reloadFailed)
const saved = computed(() => managed && props.canEdit && !busy.value && !props.dirty && !props.defaultPending && !props.conflict && !props.message && !props.reloadFailed)
const entry = reactive<SettingsSaveEntry>({
  id: props.id,
  editable: props.canEdit,
  dirty: props.dirty,
  defaultPending: props.canEdit && props.defaultPending,
  saving: props.saving,
  conflict: props.conflict,
  failed: Boolean(props.message),
  submit: save,
  focusFailure,
  revert: () => emit('revert'),
})
if (managed && registry) onBeforeUnmount(registry.register(entry))
watchEffect(() => {
  entry.editable = props.canEdit
  entry.dirty = props.dirty
  entry.defaultPending = Boolean(props.canEdit && props.defaultPending)
  entry.saving = props.saving
  entry.conflict = props.conflict
  entry.failed = Boolean(props.message)
})
</script>

<template>
  <UForm ref="form" novalidate :state="{}" :loading-auto="false" class="liwan-form" method="post" data-slot="settings-card" @submit="submit()">
    <SharedUnsavedChanges :dirty="canEdit && (dirty || saving)" />
    <SharedRecordSection :id="id" variant="panel" class="liwan-settings-anchor" :title="title" :description="description">
      <template v-if="!canEdit || $slots.actions || (managed && dirty) || showingDefault || saved" #actions>
        <slot name="actions" />
        <UBadge v-if="!canEdit" color="neutral" variant="subtle" :label="t('app.viewOnly')" />
        <UBadge v-else-if="managed && dirty" color="warning" variant="subtle" :label="t('app.unsaved')" />
        <UBadge v-else-if="showingDefault" color="neutral" variant="subtle" :label="t('app.defaultUnsaved')" data-testid="settings-card-default" />
        <UBadge v-else-if="saved" color="neutral" variant="soft" icon="i-lucide-check" :label="t('app.cardSaved')" data-testid="settings-card-saved" />
      </template>
      <div class="grid gap-4">
        <UAlert v-if="message" ref="failure" tabindex="-1" role="alert" color="error" variant="subtle" :title="t('app.saveFailed')" :description="message" />
        <div v-if="conflict" class="flex flex-wrap items-center gap-3">
          <UButton type="button" color="neutral" variant="outline" icon="i-lucide-refresh-cw" :label="t('app.reloadCurrent')" :loading="reloading" :disabled="busy" @click="emit('reload')" />
        </div>
        <UAlert v-if="reloadFailed" role="alert" color="error" variant="subtle" :title="t('app.reloadFailed')" />
        <div class="liwan-setting-rows"><slot /></div>
      </div>
    </SharedRecordSection>
    <SharedFormActions v-if="!managed && canEdit">
      <UButton type="button" color="neutral" variant="outline" class="ms-auto" :label="t('app.revert')" :disabled="busy || !dirty" @click="emit('revert')" />
      <UButton type="submit" :loading="saving" :disabled="busy || !dirty || conflict" :label="saveLabel ?? t('app.saveChanges')" />
    </SharedFormActions>
  </UForm>
</template>
