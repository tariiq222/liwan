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
  <article :data-app="props.card.id" :aria-labelledby="`${id}-title`" class="group relative flex min-w-0 items-center gap-3.5 rounded-card bg-default px-4 py-3.5 ring ring-default liwan-lift" data-testid="launcher-row">
    <span class="liwan-app-tile size-12 shrink-0 transition-transform duration-(--liwan-motion-panel) ease-(--liwan-motion-ease) group-hover:scale-105 motion-reduce:group-hover:scale-100" aria-hidden="true"><UIcon :name="props.card.icon" class="size-5.5" /></span>
    <div class="min-w-0 flex-1">
      <h3 :id="`${id}-title`" class="text-base font-semibold text-highlighted">{{ t(props.card.labelKey) }}</h3>
      <p v-if="props.description" class="text-xs leading-relaxed text-muted">{{ props.description }}</p>
    </div>
    <div class="flex shrink-0 items-center gap-2">
      <span v-if="props.card.pinnable" class="relative z-10">
        <UTooltip :text="t(props.pinned ? 'launcher.unpin' : 'launcher.pin')">
          <UButton type="button" square size="sm" color="neutral" :variant="props.pinned ? 'soft' : 'ghost'" :class="props.pinned ? 'text-primary' : undefined" icon="i-lucide-pin" :disabled="props.pinPending" data-testid="launcher-pin" :aria-pressed="props.pinned" :aria-label="`${t(props.pinned ? 'launcher.unpin' : 'launcher.pin')}: ${t(props.card.labelKey)}`" @click="emit('togglePin')" />
        </UTooltip>
      </span>
      <UButton :to="props.card.to" size="sm" color="neutral" variant="soft" class="static after:absolute after:inset-0" data-testid="launcher-open" :aria-label="`${t('launcher.open')}: ${t(props.card.labelKey)}`">{{ t('launcher.openShort') }}</UButton>
    </div>
  </article>
</template>
