<script setup lang="ts">
import type { IntegrationEventType } from '@liwan/contracts'
import { groupEventTypes, type EventTypeGroup, integrationEventOwnerLabel, integrationEventTypeLabel } from '@/utils/integrationEndpoints'

// The event types an endpoint subscribes to, one group per application that registers them. A type the endpoint holds
// that no application offers now (its application is off) stays listed under its own group so it can be unticked.
const props = defineProps<{ items: readonly IntegrationEventType[]; disabled?: boolean }>()
const selected = defineModel<string[]>({ required: true })
const { t, te } = useI18n()

const groups = computed(() => groupEventTypes(props.items, selected.value))
const itemsOf = (group: EventTypeGroup) => group.items.map(item => ({ value: item.type, label: integrationEventTypeLabel(item.type, t, te), description: item.type }))
const selectedIn = (group: EventTypeGroup) => selected.value.filter(type => group.items.some(item => item.type === type))
function setGroup(group: EventTypeGroup, chosen: string[]) {
  const others = selected.value.filter(type => !group.items.some(item => item.type === type))
  selected.value = [...others, ...chosen]
}
</script>

<template>
  <div class="grid gap-4" data-testid="integration-endpoint-event-types">
    <p v-if="!groups.length" class="text-sm text-muted" data-testid="integration-endpoint-no-types">{{ t('integrations.endpoints.form.noEventTypes') }}</p>
    <fieldset v-for="group in groups" :key="group.owner" class="grid gap-2 text-start" :data-testid="`integration-endpoint-group-${group.owner || 'unavailable'}`">
      <legend class="mb-1 text-sm font-medium text-highlighted">{{ integrationEventOwnerLabel(group.owner, t, te) }}</legend>
      <UCheckboxGroup :model-value="selectedIn(group)" :items="itemsOf(group)" :disabled="disabled" @update:model-value="setGroup(group, $event)" />
    </fieldset>
  </div>
</template>
