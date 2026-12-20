<script setup lang="ts">
import type { LockedApplicationEntry } from '@/utils/lockedApplication'
import { changeRequestTo } from '@/utils/subscription'

// One application outside the subscription on the all-applications page: its identity tile, name and description, and no price.
// It is arranged with the sales team: a subscription manager opens the request panel with this application chosen; anyone
// else is told who to ask.
const props = defineProps<{ app: LockedApplicationEntry; canRequest?: boolean; actionPending?: boolean }>()
const { t, te } = useI18n()
const id = useId()
const description = computed(() => (te(`launcher.apps.${props.app.appId}.description`) ? t(`launcher.apps.${props.app.appId}.description`) : ''))
</script>

<template>
  <article :data-app="props.app.appId" :aria-labelledby="`${id}-title`" class="group flex min-w-0 items-center gap-3.5 rounded-card bg-default px-4 py-3.5 ring ring-default" data-testid="launcher-locked-row">
    <span class="liwan-app-tile size-12 shrink-0 opacity-60" aria-hidden="true"><UIcon :name="props.app.icon" class="size-5.5" /></span>
    <div class="min-w-0 flex-1">
      <h3 :id="`${id}-title`" class="text-base font-semibold text-highlighted">{{ t(props.app.labelKey) }}</h3>
      <p v-if="description" class="text-xs leading-relaxed text-muted">{{ description }}</p>
      <p v-if="!props.canRequest" class="mt-1 text-xs text-muted" data-testid="launcher-locked-ask">{{ t('launcher.locked.ask') }}</p>
    </div>
    <div v-if="props.canRequest" class="flex shrink-0 items-center gap-2">
      <UButton
        :to="changeRequestTo({ app: props.app.appId })"
        size="sm"
        color="neutral"
        variant="outline"
        icon="i-lucide-message-square-plus"
        :disabled="props.actionPending"
        data-testid="launcher-locked-request"
        :aria-label="`${t('launcher.locked.requestLabel')}: ${t(props.app.labelKey)}`"
      >{{ t('launcher.locked.request') }}</UButton>
    </div>
  </article>
</template>
