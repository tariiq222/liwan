<script setup lang="ts">
import type { AppCardModel } from '@/composables/useAppCards'

// One application on the all-applications page: on desktop (>= sm) a balanced 3-column card with tile, title and
// quiet ghost corner pin/unpin button in the header, 2-line description, and an outline opening button in the footer;
// on phones (< sm) a compact single-row card with tile, title + 2-line description, pill pin button, and a hairline-separated launch chevron.
const props = defineProps<{ card: AppCardModel; description?: string; pinned?: boolean; pinPending?: boolean }>()
const emit = defineEmits<{ togglePin: [] }>()
const { t } = useI18n()
const id = useId()
</script>

<template>
  <article
    :data-app="props.card.id"
    :aria-labelledby="`${id}-title`"
    class="group relative flex min-w-0 items-center gap-2.5 rounded-card bg-default px-3 py-2.5 ring ring-default liwan-lift sm:grid sm:grid-cols-[auto_minmax(0,1fr)_auto] sm:grid-rows-[auto_1fr_auto] sm:items-center sm:gap-2.5 sm:p-4"
    data-testid="launcher-row"
  >
    <span
      class="liwan-app-tile size-9 shrink-0 transition-transform duration-(--liwan-motion-panel) ease-(--liwan-motion-ease) group-hover:scale-105 motion-reduce:group-hover:scale-100 sm:col-start-1 sm:row-start-1 sm:size-10"
      aria-hidden="true"
    >
      <UIcon :name="props.card.icon" class="size-4.5 sm:size-5" />
    </span>
    <div class="min-w-0 flex-1 sm:contents">
      <h3
        :id="`${id}-title`"
        class="min-w-0 text-sm leading-snug font-semibold text-highlighted sm:col-start-2 sm:row-start-1 sm:text-base"
      >
        <NuxtLink
          :to="props.card.to"
          class="block truncate rounded-inner after:absolute after:inset-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary sm:after:hidden"
        >
          {{ t(props.card.labelKey) }}
        </NuxtLink>
      </h3>
      <p
        v-if="props.description"
        class="mt-0.5 min-w-0 line-clamp-2 text-xs leading-4 text-toned sm:col-span-full sm:row-start-2 sm:mt-0 sm:self-start sm:text-[0.8125rem] sm:leading-5"
      >
        {{ props.description }}
      </p>
    </div>
    <div class="flex shrink-0 items-center gap-2.5 sm:col-start-3 sm:row-start-1 sm:justify-end">
      <span v-if="props.card.pinnable" class="relative z-10 shrink-0">
        <UTooltip :text="t(props.pinned ? 'launcher.unpin' : 'launcher.pin')">
          <UButton
            type="button"
            size="sm"
            color="neutral"
            :variant="props.pinned ? 'soft' : 'ghost'"
            icon="i-lucide-pin"
            class="liwan-touch-target relative z-10 whitespace-nowrap max-md:min-w-11 max-sm:px-2.5 max-sm:ring-1 max-sm:ring-inset max-sm:ring-default"
            :class="props.pinned ? 'text-primary' : 'text-muted hover:text-highlighted hover:bg-elevated'"
            :disabled="props.pinPending"
            data-testid="launcher-pin"
            :aria-pressed="props.pinned"
            :aria-label="`${t(props.pinned ? 'launcher.unpin' : 'launcher.pin')}: ${t(props.card.labelKey)}`"
            @click="emit('togglePin')"
          >
            {{ t(props.pinned ? 'launcher.unpinShort' : 'launcher.pinShort') }}
          </UButton>
        </UTooltip>
      </span>
      <span
        v-else
        class="shrink-0 whitespace-nowrap text-xs text-muted"
        data-testid="launcher-always-pinned"
      >
        {{ t('launcher.alwaysPinned') }}
      </span>
      <span
        class="flex self-stretch items-center border-s border-default ps-2.5 ms-0.5 sm:hidden"
        aria-hidden="true"
      >
        <UIcon
          name="i-lucide-chevron-left"
          class="size-4 shrink-0 text-muted ltr:rotate-180"
          aria-hidden="true"
          data-testid="launcher-mobile-chevron"
        />
      </span>
    </div>
    <div class="hidden sm:col-span-full sm:row-start-3 sm:mt-auto sm:flex sm:items-center sm:justify-start sm:pt-1">
      <UButton
        :to="props.card.to"
        size="sm"
        color="neutral"
        variant="outline"
        trailing-icon="i-lucide-arrow-left"
        :ui="{ trailingIcon: 'ltr:rotate-180' }"
        class="static after:absolute after:inset-0 [&:not([disabled],[aria-disabled=true])]:hover:translate-y-0 active:scale-100"
        data-testid="launcher-open"
        :aria-label="`${t('launcher.open')}: ${t(props.card.labelKey)}`"
      >{{ t('launcher.openShort') }}</UButton>
    </div>
  </article>
</template>
