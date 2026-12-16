<script setup lang="ts">
// The organisation card under the brand: the tenant's logo, or its initial on the ink tile, and its name.
const props = defineProps<{
  name: string; initial: string; logoUrl?: string | null
  companies?: readonly { id: number; name: string }[]
  currentId?: number; menuLabel?: string; disabled?: boolean; testIdPrefix?: string
}>()
const emit = defineEmits<{ select: [id: number] }>()
const items = computed(() => props.companies?.map(company => ({
  label: company.name, icon: 'i-lucide-building-2', disabled: props.disabled,
  type: 'checkbox' as const, checked: company.id === props.currentId,
  onSelect(event: Event) {
    if (company.id === props.currentId) event.preventDefault()
    else if (!props.disabled) emit('select', company.id)
  },
})) ?? [])
const testId = computed(() => `${props.testIdPrefix ?? ''}shell-org`)
</script>

<template>
  <UDropdownMenu v-if="items.length > 1" :items="items" :disabled="props.disabled" :content="{ align: 'start', sideOffset: 6 }"
    :ui="{ content: 'min-w-52 w-(--reka-dropdown-menu-trigger-width)', item: 'pointer-coarse:min-h-[44px]' }">
    <button type="button" class="liwan-side-org" :data-testid="testId" :disabled="props.disabled" :aria-label="props.menuLabel ? `${props.name} — ${props.menuLabel}` : props.name">
      <span data-slot="initial" aria-hidden="true">{{ props.initial }}</span>
      <span data-slot="name">{{ props.name }}</span>
      <UIcon name="i-lucide-chevron-down" class="ms-auto size-4 shrink-0 text-muted" data-slot="chevron" aria-hidden="true" />
    </button>
  </UDropdownMenu>
  <ShellTip v-else :label="props.name">
    <div class="liwan-side-org" :data-testid="testId">
      <img v-if="props.logoUrl" :src="props.logoUrl" alt="">
      <span v-else data-slot="initial" aria-hidden="true">{{ props.initial }}</span>
      <span data-slot="name">{{ props.name }}</span>
    </div>
  </ShellTip>
</template>
