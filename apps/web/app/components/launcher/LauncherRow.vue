<script setup lang="ts">
import type { AppCardModel } from '@/composables/useAppCards'

// One application on the all-applications page: its tile, name and tagline, a pin for the sidebar list (a core
// application, which the sidebar's icon row always shows, takes none) and the button that opens it.
const props = defineProps<{ card: AppCardModel; description?: string; pinned?: boolean; pinPending?: boolean }>()
const emit = defineEmits<{ togglePin: [] }>()
const { t } = useI18n()
const id = useId()
</script>

<template>
  <article :data-app="props.card.id" :aria-labelledby="`${id}-title`" class="group relative flex min-w-0 flex-col gap-3 rounded-card bg-default p-(--liwan-card-pad) ring ring-default liwan-lift" data-testid="launcher-row">
    <div class="flex items-center gap-3">
      <span class="liwan-app-tile size-11 shrink-0 transition-transform duration-(--liwan-motion-panel) ease-(--liwan-motion-ease) group-hover:scale-105 motion-reduce:group-hover:scale-100" aria-hidden="true"><UIcon :name="props.card.icon" class="size-5" /></span>
      <h3 :id="`${id}-title`" class="min-w-0 flex-1 text-base font-semibold text-highlighted">{{ t(props.card.labelKey) }}</h3>
    </div>
    <p v-if="props.description" class="text-xs leading-relaxed text-muted">{{ props.description }}</p>
    <div class="mt-auto flex items-center justify-between gap-2 pt-1">
      <span v-if="props.card.pinnable" class="relative z-10">
        <UTooltip :text="t(props.pinned ? 'launcher.unpin' : 'launcher.pin')">
          <UButton
            type="button"
            size="sm"
            :color="props.pinned ? 'primary' : 'neutral'"
            :variant="props.pinned ? 'soft' : 'outline'"
            icon="i-lucide-pin"
            :disabled="props.pinPending"
            data-testid="launcher-pin"
            :aria-pressed="props.pinned"
            :aria-label="`${t(props.pinned ? 'launcher.unpin' : 'launcher.pin')}: ${t(props.card.labelKey)}`"
            @click="emit('togglePin')"
          >{{ t(props.pinned ? 'launcher.pinned' : 'launcher.pinShort') }}</UButton>
        </UTooltip>
      </span>
      <UBadge v-else color="neutral" variant="subtle" size="sm" data-testid="launcher-always-pinned">{{ t('launcher.alwaysPinned') }}</UBadge>
      <UButton :to="props.card.to" size="sm" color="neutral" variant="soft" class="static after:absolute after:inset-0" data-testid="launcher-open" :aria-label="`${t('launcher.open')}: ${t(props.card.labelKey)}`">{{ t('launcher.openShort') }}</UButton>
    </div>
  </article>
</template>
