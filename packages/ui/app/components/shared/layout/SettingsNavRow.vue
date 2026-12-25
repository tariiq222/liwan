<script setup lang="ts">
/*
 * One row inside SharedSettingsNavList: leads with an optional soft-tinted icon tile, title, optional status
 * dot and status badge, muted summary, and optional inline disabled explanation. Renders as a single-root
 * NuxtLink when `to` is active (no inline control), a button when `clickable` (no inline control), or a
 * labelled group row when hosting an inline control in the default slot or when disabled.
 */
import type { RouteLocationRaw } from 'vue-router'
import type { IconTint } from '../../../types/shell'
import type { StatusTone } from '../../../utils/statusTone'

const props = withDefaults(defineProps<{
  label: string
  summary?: string
  icon?: string
  tint?: IconTint
  to?: RouteLocationRaw
  clickable?: boolean
  status?: 'ok' | 'warn' | 'off' | 'info'
  badge?: string
  badgeTone?: StatusTone
  disabled?: boolean
  disabledReason?: string
  id?: string
  testId?: string
}>(), { tint: 'ink', badgeTone: 'neutral' })

const emit = defineEmits<{ select: [] }>()
const slots = useSlots()
defineSlots<{
  default?: () => unknown
  summary?: () => unknown
  trailing?: () => unknown
}>()

const fallbackId = useId()
const rowId = computed(() => props.id ?? fallbackId)
const hasControl = computed(() => Boolean(slots.default))
const isLink = computed(() => Boolean(props.to) && !props.disabled && !hasControl.value)
const isButton = computed(() => Boolean(props.clickable) && !hasControl.value)
</script>

<template>
  <NuxtLink
    v-if="isLink"
    :id="props.id"
    :to="props.to!"
    class="liwan-settings-nav-row"
    :data-testid="props.testId"
    data-slot="settings-nav-row"
  >
    <span v-if="props.icon" class="liwan-icon-tile liwan-icon-tile--md" :data-tint="props.tint" aria-hidden="true">
      <UIcon :name="props.icon" class="size-4.5" />
    </span>
    <div class="min-w-0 flex-1">
      <div class="flex flex-wrap items-center gap-2">
        <span :id="`${rowId}-label`" class="text-sm font-semibold text-highlighted">{{ props.label }}</span>
        <span v-if="props.status" class="liwan-settings-status-dot" :data-status="props.status" aria-hidden="true" />
        <SharedStatusBadge v-if="props.badge" :tone="props.badgeTone" :label="props.badge" />
      </div>
      <p v-if="props.summary || slots.summary" class="mt-0.5 text-[0.8125rem] leading-5 text-muted">
        <slot name="summary">{{ props.summary }}</slot>
      </p>
      <p v-if="props.disabledReason" class="mt-1.5 flex items-start gap-1.5 text-[0.8125rem] leading-5 text-status-warning-foreground" data-slot="settings-nav-row-reason">
        <UIcon name="i-lucide-info" aria-hidden="true" class="mt-0.5 size-4 shrink-0" />
        <span>{{ props.disabledReason }}</span>
      </p>
    </div>
    <div v-if="slots.trailing" class="shrink-0">
      <slot name="trailing" />
    </div>
    <UIcon name="i-lucide-chevron-right" class="size-4 shrink-0 text-muted rtl:rotate-180" aria-hidden="true" />
  </NuxtLink>

  <button
    v-else-if="isButton"
    :id="props.id"
    type="button"
    :disabled="props.disabled"
    class="liwan-settings-nav-row"
    :data-disabled="props.disabled ? 'true' : undefined"
    :data-testid="props.testId"
    data-slot="settings-nav-row"
    @click="emit('select')"
  >
    <span v-if="props.icon" class="liwan-icon-tile liwan-icon-tile--md" :data-tint="props.tint" aria-hidden="true">
      <UIcon :name="props.icon" class="size-4.5" />
    </span>
    <div class="min-w-0 flex-1">
      <div class="flex flex-wrap items-center gap-2">
        <span :id="`${rowId}-label`" class="text-sm font-semibold text-highlighted">{{ props.label }}</span>
        <span v-if="props.status" class="liwan-settings-status-dot" :data-status="props.status" aria-hidden="true" />
        <SharedStatusBadge v-if="props.badge" :tone="props.badgeTone" :label="props.badge" />
      </div>
      <p v-if="props.summary || slots.summary" class="mt-0.5 text-[0.8125rem] leading-5 text-muted">
        <slot name="summary">{{ props.summary }}</slot>
      </p>
      <p v-if="props.disabledReason" class="mt-1.5 flex items-start gap-1.5 text-[0.8125rem] leading-5 text-status-warning-foreground" data-slot="settings-nav-row-reason">
        <UIcon name="i-lucide-info" aria-hidden="true" class="mt-0.5 size-4 shrink-0" />
        <span>{{ props.disabledReason }}</span>
      </p>
    </div>
    <div v-if="slots.trailing" class="shrink-0">
      <slot name="trailing" />
    </div>
    <UIcon name="i-lucide-chevron-right" class="size-4 shrink-0 text-muted rtl:rotate-180" aria-hidden="true" />
  </button>

  <div
    v-else
    :id="props.id"
    role="group"
    :aria-labelledby="`${rowId}-label`"
    class="liwan-settings-nav-row"
    :data-has-control="hasControl ? 'true' : undefined"
    :data-disabled="props.disabled ? 'true' : undefined"
    :data-testid="props.testId"
    data-slot="settings-nav-row"
  >
    <span v-if="props.icon" class="liwan-icon-tile liwan-icon-tile--md" :data-tint="props.tint" aria-hidden="true">
      <UIcon :name="props.icon" class="size-4.5" />
    </span>
    <div class="min-w-0 flex-1">
      <div class="flex flex-wrap items-center gap-2">
        <span :id="`${rowId}-label`" class="text-sm font-semibold text-highlighted">{{ props.label }}</span>
        <span v-if="props.status" class="liwan-settings-status-dot" :data-status="props.status" aria-hidden="true" />
        <SharedStatusBadge v-if="props.badge" :tone="props.badgeTone" :label="props.badge" />
      </div>
      <p v-if="props.summary || slots.summary" class="mt-0.5 text-[0.8125rem] leading-5 text-muted">
        <slot name="summary">{{ props.summary }}</slot>
      </p>
      <p v-if="props.disabledReason" class="mt-1.5 flex items-start gap-1.5 text-[0.8125rem] leading-5 text-status-warning-foreground" data-slot="settings-nav-row-reason">
        <UIcon name="i-lucide-info" aria-hidden="true" class="mt-0.5 size-4 shrink-0" />
        <span>{{ props.disabledReason }}</span>
      </p>
    </div>
    <div v-if="slots.trailing" class="shrink-0">
      <slot name="trailing" />
    </div>
    <div v-if="hasControl" class="liwan-settings-nav-row-control shrink-0">
      <slot />
    </div>
  </div>
</template>
