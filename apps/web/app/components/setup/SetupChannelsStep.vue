<script setup lang="ts">
import type { SetupTargetAccess } from '@/composables/setup/setupSteps'

const props = defineProps<{
  access: SetupTargetAccess
  isSaas: boolean
  busy?: boolean
}>()
const emit = defineEmits<{
  done: []
  skip: []
  goApps: []
  navigate: []
}>()

const { t } = useI18n()
const hydrated = useHydrated()

const channelOptions = [
  { key: 'whatsapp', icon: 'i-liwan-whatsapp' },
  { key: 'email', icon: 'i-lucide-mail' },
  { key: 'social', icon: 'i-lucide-messages-square' },
] as const
</script>

<template>
  <div class="flex flex-col gap-5" data-testid="setup-step-panel-channels">
    <div class="space-y-1">
      <h3 class="text-base font-semibold text-highlighted">{{ t('setup.steps.channels.title') }}</h3>
      <p class="text-sm text-muted">{{ t('setup.steps.channels.purpose') }}</p>
    </div>

    <!-- Open: direct channel setup action -->
    <template v-if="props.access.kind === 'open'">
      <div class="grid gap-3 sm:grid-cols-3" data-testid="setup-channels-open">
        <SharedSubCard v-for="item in channelOptions" :key="item.key">
          <div class="flex items-start gap-2.5">
            <span class="grid size-8 shrink-0 place-items-center rounded-inner bg-primary/10 text-primary" aria-hidden="true">
              <UIcon :name="item.icon" class="size-4" />
            </span>
            <div class="min-w-0 space-y-0.5">
              <p class="text-sm font-semibold text-highlighted">{{ t(`setup.channels.items.${item.key}.title`) }}</p>
              <p class="text-xs text-muted">{{ t(`setup.channels.items.${item.key}.description`) }}</p>
            </div>
          </div>
        </SharedSubCard>
      </div>

      <div class="flex flex-wrap items-center justify-between gap-3 rounded-card border border-default bg-elevated/40 p-4">
        <p class="text-sm text-muted">{{ t('setup.channels.openHint') }}</p>
        <UButton
          :to="props.access.to"
          color="neutral"
          variant="outline"
          icon="i-lucide-external-link"
          :label="t('setup.steps.channels.action')"
          data-testid="setup-channels-open-link"
          @click="emit('navigate')"
        />
      </div>
    </template>

    <!-- Feature not in plan: calm neutral card + optional jump to Step 2 in SaaS -->
    <SharedSubCard v-else-if="props.access.kind === 'feature'" data-testid="setup-channels-feature">
      <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div class="space-y-1">
          <p class="text-sm font-semibold text-highlighted">{{ t('setup.channels.outOfPlanTitle') }}</p>
          <p class="text-sm text-muted">{{ t('setup.notes.feature') }}</p>
        </div>
        <UButton
          v-if="props.isSaas"
          type="button"
          color="neutral"
          variant="outline"
          :label="t('setup.channels.goToApps')"
          :disabled="!hydrated"
          data-testid="setup-channels-go-apps"
          @click="emit('goApps')"
        />
      </div>
    </SharedSubCard>

    <!-- Permission held by another role: calm neutral note -->
    <SharedSubCard v-else data-testid="setup-channels-permission">
      <div class="flex items-start gap-3">
        <UIcon name="i-lucide-user-check" class="mt-0.5 size-5 shrink-0 text-muted" aria-hidden="true" />
        <div class="space-y-1">
          <p class="text-sm font-semibold text-highlighted">{{ t('setup.steps.channels.holder') }}</p>
          <p class="text-sm text-muted">{{ t('setup.notes.permissionHolder', { holder: t('setup.steps.channels.holder') }) }}</p>
        </div>
      </div>
    </SharedSubCard>

    <div class="flex flex-wrap items-center justify-end gap-2 border-t border-default pt-4">
      <UButton
        type="button"
        color="neutral"
        variant="outline"
        :label="t('setup.actions.skip')"
        :disabled="!hydrated || props.busy"
        class="pointer-coarse:min-h-11"
        data-testid="setup-channels-skip"
        @click="emit('skip')"
      />
      <UButton
        v-if="props.access.kind === 'open'"
        type="button"
        color="primary"
        :label="t('setup.actions.continue')"
        :loading="props.busy"
        :disabled="!hydrated || props.busy"
        class="pointer-coarse:min-h-11"
        data-testid="setup-channels-done"
        @click="emit('done')"
      />
    </div>
  </div>
</template>
