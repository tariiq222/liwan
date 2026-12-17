<script setup lang="ts">
import type { AppCardModel } from '@/composables/useAppCards'

// One application on the all-applications page: compact single row on phones (stretched link + labelled pin toggle +
// trailing launch chevron) and a compact 3-column desktop card (tile + title, 2-line description, sm pin toggle and sm open button).
const props = defineProps<{ card: AppCardModel; description?: string; pinned?: boolean; pinPending?: boolean }>()
const emit = defineEmits<{ togglePin: [] }>()
const { t } = useI18n()
const id = useId()
</script>

<template>
  <article
    :data-app="props.card.id"
    :aria-labelledby="`${id}-title`"
    class="group relative grid min-w-0 grid-cols-[auto_minmax(0,1fr)_auto] grid-rows-[auto_auto] items-center gap-x-3 gap-y-0.5 rounded-card bg-default px-3.5 py-2.5 ring ring-default liwan-lift sm:grid-cols-[auto_minmax(0,1fr)] sm:grid-rows-[auto_1fr_auto] sm:items-start sm:gap-2.5 sm:p-4"
    data-testid="launcher-row"
  >
    <span
      class="liwan-app-tile col-start-1 row-span-2 row-start-1 size-10 shrink-0 self-center transition-transform duration-(--liwan-motion-panel) ease-(--liwan-motion-ease) group-hover:scale-105 motion-reduce:group-hover:scale-100 sm:row-span-1"
      aria-hidden="true"
    >
      <UIcon :name="props.card.icon" class="size-5" />
    </span>
    <h3
      :id="`${id}-title`"
      :class="['col-start-2 row-start-1 min-w-0 text-sm font-semibold text-highlighted sm:self-center sm:text-base', props.description ? 'self-end' : 'row-span-2 self-center sm:row-span-1']"
    >
      <NuxtLink
        :to="props.card.to"
        class="block truncate rounded-inner after:absolute after:inset-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
      >
        {{ t(props.card.labelKey) }}
      </NuxtLink>
    </h3>
    <p
      v-if="props.description"
      class="col-start-2 row-start-2 min-w-0 self-start line-clamp-1 text-xs leading-5 text-toned sm:col-span-2 sm:col-start-1 sm:line-clamp-2 sm:text-sm"
    >
      {{ props.description }}
    </p>
    <div class="col-start-3 row-span-2 row-start-1 flex shrink-0 items-center justify-end gap-2 self-center sm:col-span-2 sm:col-start-1 sm:row-span-1 sm:row-start-3 sm:mt-auto sm:justify-between sm:pt-1">
      <span v-if="props.card.pinnable" class="relative z-10">
        <UTooltip :text="t(props.pinned ? 'launcher.unpin' : 'launcher.pin')">
          <UButton
            type="button"
            size="sm"
            :color="props.pinned ? 'primary' : 'neutral'"
            :variant="props.pinned ? 'soft' : 'outline'"
            :icon="props.pinned ? 'i-lucide-pin-off' : 'i-lucide-pin'"
            :class="[
              'min-h-10 px-2.5 sm:min-h-(--liwan-control-h-sm) sm:px-3.5',
              props.pinned && 'ring-1 ring-inset ring-primary/30',
            ]"
            :disabled="props.pinPending"
            data-testid="launcher-pin"
            :aria-pressed="props.pinned"
            :aria-label="`${t(props.pinned ? 'launcher.unpin' : 'launcher.pin')}: ${t(props.card.labelKey)}`"
            @click="emit('togglePin')"
          >
            <template v-if="props.pinned"><span class="sm:hidden">{{ t('launcher.pinnedShort') }}</span><span class="hidden sm:inline">{{ t('launcher.unpinShort') }}</span></template>
            <span v-else>{{ t('launcher.pinShort') }}</span>
          </UButton>
        </UTooltip>
      </span>
      <span
        v-else
        class="inline-flex items-center gap-1 whitespace-nowrap text-xs text-muted"
        data-testid="launcher-always-pinned"
      >
        <UIcon name="i-lucide-pin" class="size-3.5 shrink-0" aria-hidden="true" />
        {{ t('launcher.alwaysPinned') }}
      </span>
      <UButton
        :to="props.card.to"
        size="sm"
        color="neutral"
        variant="outline"
        class="relative z-10 hidden sm:inline-flex"
        data-testid="launcher-open"
        :aria-label="`${t('launcher.open')}: ${t(props.card.labelKey)}`"
      >{{ t('launcher.openShort') }}</UButton>
      <UIcon name="i-lucide-chevron-left" class="size-4 shrink-0 text-muted ltr:rotate-180 sm:hidden" aria-hidden="true" data-testid="launcher-mobile-chevron" />
    </div>
  </article>
</template>
