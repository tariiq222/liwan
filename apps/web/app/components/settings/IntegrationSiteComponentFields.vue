<script setup lang="ts">
import type { IntegrationSite, IntegrationSiteField } from '@liwan/contracts'
import { emptyRow, siteFieldHint, siteLabel, takesOptions, type IntegrationSiteFieldDraft, type IntegrationSiteRow, type IntegrationSiteValue } from '@/utils/integrationSites'
import IntegrationSiteOptionsAlert from './IntegrationSiteOptionsAlert.vue'
import IntegrationSiteValueField from './IntegrationSiteValueField.vue'

// The fields one component declares, drawn generically: a single value per field, and for a rows field one block per
// row with its columns, under the rules of the columns and what failed to load for them. `saved` is the site's stored values, used to name what is already chosen.
const props = defineProps<{
  componentKey: string
  fields: readonly IntegrationSiteField[]
  saved?: IntegrationSite['components'][number]['values']
  errors?: Record<string, string>
  disabled?: boolean
}>()
const values = defineModel<Record<string, IntegrationSiteFieldDraft>>({ required: true })
const { t, te } = useI18n()
const idBase = useId()

/** Every saved `{id, name}` under one field or column. */
function known(field: string, column?: string) {
  const stored: unknown[] = [props.saved?.[field]].flat()
  const picked = column ? stored.map(row => (row as Record<string, unknown> | undefined)?.[column]) : stored
  return picked.filter((item): item is { id: number; name: string } => typeof item === 'object' && item !== null && 'name' in item && 'id' in item)
}

/** The rules of the columns of a rows field, each with the label it belongs to. */
const rules = (field: IntegrationSiteField) => (field.columns ?? []).flatMap((column) => {
  const rule = siteFieldHint(props.componentKey, `${field.name}.${column.name}`, t, te)
  return rule ? [{ name: column.name, label: siteLabel(column.label, t, te), rule }] : []
})

const rows = (name: string) => (values.value[name] ?? []) as IntegrationSiteRow[]
const set = (name: string, value: IntegrationSiteFieldDraft) => { values.value = { ...values.value, [name]: value } }
const setColumn = (name: string, index: number, column: string, value: IntegrationSiteValue) =>
  set(name, rows(name).map((row, at) => (at === index ? { ...row, [column]: value } : row)))
const addRow = (field: IntegrationSiteField) => set(field.name, [...rows(field.name), emptyRow(field)])
const removeRow = (name: string, index: number) => set(name, rows(name).filter((_, at) => at !== index))
</script>

<template>
  <div class="grid gap-4 text-start">
    <template v-for="field in fields" :key="field.name">
      <fieldset v-if="field.type === 'rows'" class="grid min-w-0 gap-3" :aria-describedby="rules(field).length ? `${idBase}-${field.name}` : undefined" :data-testid="`integration-site-rows-${field.name}`">
        <legend class="mb-1 text-sm font-medium text-highlighted">{{ siteLabel(field.label, t, te) }}</legend>
        <div v-if="rules(field).length" :id="`${idBase}-${field.name}`" class="grid gap-1 text-sm text-muted">
          <p v-for="item in rules(field)" :key="item.name"><span class="font-medium">{{ item.label }}:</span> {{ item.rule }}</p>
        </div>
        <IntegrationSiteOptionsAlert v-for="column in (field.columns ?? []).filter(takesOptions)" :key="column.name" :component-key="componentKey" :path="`${field.name}.${column.name}`" :name="siteLabel(column.label, t, te)" :disabled="disabled" />
        <SharedSubCard v-for="(row, index) in rows(field.name)" :key="index">
          <div class="flex min-w-0 flex-wrap items-end gap-3">
            <div v-for="column in field.columns" :key="column.name" class="min-w-0 flex-1 basis-48">
              <IntegrationSiteValueField
                in-row
                :component-key="componentKey"
                :path="`${field.name}.${column.name}`"
                :field="column"
                :known="known(field.name, column.name)"
                :disabled="disabled"
                :model-value="row[column.name] ?? null"
                @update:model-value="setColumn(field.name, index, column.name, $event as IntegrationSiteValue)"
              />
            </div>
            <UButton color="neutral" variant="ghost" icon="i-lucide-trash-2" :aria-label="`${t('integrations.sites.components.removeRow')}: ${t('integrations.sites.components.row', { n: index + 1 })}`" :disabled="disabled" :data-testid="`integration-site-row-remove-${field.name}-${index}`" @click="removeRow(field.name, index)" />
          </div>
        </SharedSubCard>
        <UButton color="neutral" variant="outline" icon="i-lucide-plus" class="justify-self-start" :label="t('integrations.sites.components.addRow')" :disabled="disabled" :data-testid="`integration-site-row-add-${field.name}`" @click="addRow(field)" />
        <p v-if="errors?.[field.name]" role="alert" class="text-sm text-error">{{ errors[field.name] }}</p>
      </fieldset>
      <IntegrationSiteValueField
        v-else
        :component-key="componentKey"
        :path="field.name"
        :field="field"
        :known="known(field.name)"
        :error="errors?.[field.name]"
        :disabled="disabled"
        :model-value="(values[field.name] ?? null) as IntegrationSiteValue | number[]"
        @update:model-value="set(field.name, $event)"
      />
    </template>
  </div>
</template>
