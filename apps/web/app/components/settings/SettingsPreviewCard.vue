<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'

// A settings card that previews the latest rows of a long list, with optional inline quick search, and ends with a link to the full list page.
defineProps<{
  title: string
  description?: string
  allLabel: string
  allTo: RouteLocationRaw
  testId?: string
  search?: string
  searchPlaceholder?: string
  searchTestId?: string
}>()
const emit = defineEmits<{ 'update:search': [value: string] }>()
const { t } = useI18n()
</script>

<template>
  <SharedRecordSection variant="list" :title="title" :description="description ?? t('settings.preview.latest')" :data-testid="testId">
    <template v-if="$slots.actions" #actions><slot name="actions" /></template>
    <div v-if="searchPlaceholder" class="border-b border-default px-(--liwan-card-pad) py-2.5">
      <UInput
        :model-value="search ?? ''"
        size="sm"
        icon="i-lucide-search"
        class="w-full max-w-xs"
        :placeholder="searchPlaceholder"
        :aria-label="searchPlaceholder"
        :data-testid="searchTestId"
        @update:model-value="emit('update:search', String($event ?? ''))"
      >
        <template v-if="search" #trailing>
          <UButton
            type="button"
            color="neutral"
            variant="ghost"
            size="xs"
            square
            icon="i-lucide-x"
            :aria-label="t('settings.preview.clearSearch')"
            @click="emit('update:search', '')"
          />
        </template>
      </UInput>
    </div>
    <slot />
    <div class="flex justify-start px-(--liwan-card-pad) py-3">
      <NuxtLink :to="allTo" class="inline-flex items-center gap-1 text-sm font-medium text-primary focus-visible:outline-2 focus-visible:outline-primary motion-reduce:transition-none">
        {{ allLabel }}
        <UIcon name="i-lucide-chevron-left" class="size-4 ltr:rotate-180" aria-hidden="true" />
      </NuxtLink>
    </div>
  </SharedRecordSection>
</template>
