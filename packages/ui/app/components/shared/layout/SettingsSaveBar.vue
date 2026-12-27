<script setup lang="ts">
/*
 * The one save bar of a settings page (DESIGN.md §6): at rest it sits in normal document flow below the cards showing a
 * quiet saved status, or an actionable default-confirmation prompt when a card still holds unconfirmed system defaults;
 * once a card is edited, saving, or failed it sticks to the bottom of the viewport, counts the edited cards, says so
 * when one of them failed, and saves every edited or default-pending card at once or reverts edited cards through the
 * page registry (`useSettingsSave`). Cards keep their own errors and a conflicted card stays locked, so the bar never
 * bypasses a card's state. With nothing registered the bar renders nothing. The announcement is a separate polite live
 * region that stays mounted (a region created together with its text is usually not announced); the visible sentence is
 * not a live region, so nothing is read twice. Both actionable buttons draw their own focus ring: the actionable bar is
 * `bg-inverted`, where the stock `outline-inverted/25` is the bar's own colour. `outline-default` is `--ui-border`, a
 * light line (#e2e6ec, 14:1 on the dark bar #1c1917) in light mode and a dark one (#393e49, 10.7:1 on the white bar) in
 * dark mode.
 */
import { useSettingsSaveRegistry } from '../../../composables/useSettingsSave'

const registry = useSettingsSaveRegistry()
const { t } = useI18n()
const hydrated = useHydrated()
const pending = computed(() => registry?.pending.value ?? 0)
const defaultsPending = computed(() => registry?.defaultsPending.value ?? 0)
const saving = computed(() => registry?.saving.value ?? false)
const failed = computed(() => registry?.failed.value ?? false)
const actionable = computed(() => pending.value > 0 || saving.value || failed.value)
// Both rest states wait for hydration: cards mounted behind async SSR queries register after the sibling bar renders during SSR.
const confirmingDefaults = computed(() => hydrated.value && !actionable.value && defaultsPending.value > 0)
const saved = computed(() => hydrated.value && Boolean(registry?.total.value) && !actionable.value && !confirmingDefaults.value)
const busy = computed(() => !hydrated.value || saving.value)
const summary = computed(() => failed.value ? t('app.saveSomeFailed') : t('app.unsavedCount', { n: pending.value }))
// The always-mounted live region reads the summary when the bar appears or its count changes, and is emptied when the bar goes.
const announcement = computed(() => actionable.value ? summary.value : '')
</script>

<template>
  <p class="sr-only" aria-live="polite" aria-atomic="true" data-testid="settings-save-bar-announcement">{{ announcement }}</p>
  <div
    v-if="actionable || confirmingDefaults || saved"
    class="flex flex-wrap items-center justify-between gap-3 rounded-surface px-4 py-2"
    :class="actionable
      ? 'sticky bottom-[calc(var(--shell-tabbar-height)+env(safe-area-inset-bottom)+1rem)] z-10 bg-inverted text-inverted shadow-lg md:bottom-4'
      : 'bg-default ring ring-default'"
    role="region"
    :aria-label="t('app.saveBar')"
    :data-testid="saved ? 'settings-saved-bar' : confirmingDefaults ? 'settings-defaults-bar' : 'settings-save-bar'"
    data-slot="settings-save-bar"
  >
    <p v-if="saved" class="flex min-w-0 flex-1 items-center gap-1.5 text-sm font-medium text-highlighted">
      <UIcon name="i-lucide-circle-check" class="size-4 shrink-0 text-success" aria-hidden="true" />
      <span>{{ t('app.allSaved') }}</span>
    </p>
    <p v-else-if="confirmingDefaults" class="flex min-w-0 flex-1 items-center gap-1.5 text-sm font-medium text-highlighted">
      <UIcon name="i-lucide-info" class="size-4 shrink-0 text-info" aria-hidden="true" />
      <span>{{ t('app.defaultsPending') }}</span>
    </p>
    <p v-else class="text-sm">{{ summary }}</p>
    <UButton v-if="saved" type="button" color="neutral" variant="subtle" :label="t('app.saveChanges')" :disabled="true" data-testid="settings-saved-bar-save" />
    <UButton
      v-else-if="confirmingDefaults"
      type="button"
      color="primary"
      variant="solid"
      :label="t('app.confirmDefault')"
      :loading="saving"
      :disabled="busy"
      data-testid="settings-save-bar-confirm-default"
      @click="registry?.saveAll()"
    />
    <div v-else class="flex items-center gap-2">
      <UButton
        type="button"
        color="neutral"
        variant="ghost"
        class="text-inverted ring ring-inset ring-current/40 hover:bg-transparent hover:text-inverted hover:ring-current focus-visible:outline-default focus-visible:outline-2 focus-visible:outline-offset-2"
        :label="t('app.revert')"
        :disabled="busy"
        data-testid="settings-save-bar-revert"
        @click="registry?.revertAll()"
      />
      <UButton
        type="button"
        color="neutral"
        variant="solid"
        class="bg-default text-highlighted hover:bg-elevated disabled:bg-default aria-disabled:bg-default disabled:opacity-60 focus-visible:outline-default focus-visible:outline-2 focus-visible:outline-offset-2"
        :label="t('app.saveChanges')"
        :loading="saving"
        :disabled="busy"
        data-testid="settings-save-bar-save"
        @click="registry?.saveAll()"
      />
    </div>
  </div>
</template>
