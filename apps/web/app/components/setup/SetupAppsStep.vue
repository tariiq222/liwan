<script setup lang="ts">
import { useAppCards } from '@/composables/useAppCards'
import { useRailPins } from '@/composables/useRailPins'
import { isSetupSaas } from '@/composables/setup/useSetupWizard'
import { canRequestChange } from '@/utils/customerCapabilities'
import { lockedApplications } from '@/utils/lockedApplication'
import { changeRequestTo } from '@/utils/subscription'

const props = defineProps<{ busy?: boolean }>()
const emit = defineEmits<{
  done: []
  skip: []
  navigate: []
}>()

const { t, te } = useI18n()
const hydrated = useHydrated()
const { me } = useMe()
const { cards } = useAppCards({ assistant: false })
const { pins, toggle } = useRailPins(() => cards.value.filter(card => card.pinnable).map(card => card.id))

const showLocked = computed(() => me.value !== null && isSetupSaas(me.value.commercial?.mode))
const lockedApps = computed(() => lockedApplications(me.value))
const canRequest = computed(() => canRequestChange(me.value))

const descriptionOf = (id: string) => (te(`launcher.apps.${id}.description`) ? t(`launcher.apps.${id}.description`) : '')
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="setup-step-panel-apps">
    <div class="space-y-1">
      <h3 class="text-base font-semibold text-highlighted">{{ t('setup.steps.apps.title') }}</h3>
      <p class="text-sm text-muted">{{ t('setup.steps.apps.purpose') }}</p>
    </div>

    <!-- Active / Included Workspace Apps & Sidebar Pinning -->
    <section class="space-y-3" data-testid="setup-apps-included">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h4 class="text-sm font-semibold text-highlighted">{{ t('setup.apps.includedTitle') }}</h4>
        <span class="text-xs text-muted">{{ t('setup.apps.pinHint') }}</span>
      </div>

      <div v-if="cards.length" class="grid gap-2.5 sm:grid-cols-2">
        <div
          v-for="card in cards"
          :key="card.id"
          :data-app="card.id"
          class="flex min-w-0 items-center gap-3 rounded-card border border-default bg-default p-3"
          data-testid="setup-app-card"
        >
          <span class="liwan-app-tile size-10 shrink-0" aria-hidden="true">
            <UIcon :name="card.icon" class="size-5" />
          </span>
          <div class="min-w-0 flex-1">
            <p class="truncate text-sm font-semibold text-highlighted">{{ t(card.labelKey) }}</p>
            <p v-if="descriptionOf(card.id)" class="truncate text-xs text-muted">{{ descriptionOf(card.id) }}</p>
          </div>
          <UButton
            v-if="card.pinnable"
            size="xs"
            color="neutral"
            :variant="pins.includes(card.id) ? 'soft' : 'outline'"
            :icon="pins.includes(card.id) ? 'i-lucide-pin' : 'i-lucide-pin-off'"
            :label="pins.includes(card.id) ? t('setup.apps.pinned') : t('setup.apps.pin')"
            :aria-pressed="pins.includes(card.id)"
            :disabled="!hydrated"
            :data-testid="`setup-app-pin-${card.id}`"
            @click="toggle(card.id)"
          />
          <SharedStatusBadge v-else tone="neutral" size="sm" :label="t('setup.apps.includedBadge')" />
        </div>
      </div>
      <p v-else class="text-sm text-muted">{{ t('setup.apps.noActiveApps') }}</p>
    </section>

    <!-- Applications outside the subscription: arranged with the sales team, never priced here (hidden in non_saas per Rule R8) -->
    <section v-if="showLocked" class="space-y-3 border-t border-default pt-5" data-testid="setup-apps-locked">
      <h4 class="text-sm font-semibold text-highlighted">{{ t('setup.apps.lockedTitle') }}</h4>
      <p class="text-sm text-muted">{{ t('setup.apps.lockedBody') }}</p>
      <ul v-if="lockedApps.length" class="flex flex-wrap gap-2" data-testid="setup-apps-locked-list">
        <li v-for="app in lockedApps" :key="app.appId"><SharedStatusBadge tone="neutral" variant="subtle" :label="t(app.labelKey)" /></li>
      </ul>
      <UButton
        v-if="canRequest"
        :to="changeRequestTo({ topic: 'apps' })"
        color="neutral"
        variant="outline"
        icon="i-lucide-message-square-plus"
        :label="t('setup.apps.request')"
        :disabled="!hydrated"
        data-testid="setup-apps-request"
        @click="emit('navigate')"
      />
      <p v-else class="text-xs text-muted" data-testid="setup-apps-ask">{{ t('setup.apps.ask') }}</p>
    </section>

    <div class="flex flex-wrap items-center justify-end gap-2 border-t border-default pt-4">
      <UButton
        type="button"
        color="neutral"
        variant="outline"
        :label="t('setup.actions.skip')"
        :disabled="!hydrated || props.busy"
        class="pointer-coarse:min-h-11"
        data-testid="setup-apps-skip"
        @click="emit('skip')"
      />
      <UButton
        type="button"
        color="primary"
        :label="t('setup.actions.continue')"
        :loading="props.busy"
        :disabled="!hydrated || props.busy"
        class="pointer-coarse:min-h-11"
        data-testid="setup-apps-done"
        @click="emit('done')"
      />
    </div>
  </div>
</template>
