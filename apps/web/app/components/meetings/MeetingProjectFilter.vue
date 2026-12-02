<script setup lang="ts">
const props = defineProps<{
  modelValue?: number
  disabled?: boolean
  id?: string
  hideLabel?: boolean
  label?: string
}>()
const emit = defineEmits<{
  'update:modelValue': [value: number | undefined]
  'resolved-name': [value: string]
}>()

const { t } = useI18n()
const hydrated = useHydrated()
const { available: canReadProjects, query: projectQuery } = useRecordPicker('project')
const projectSearch = ref('')

const selectedProject = computed(() => (projectQuery.data.value ?? []).find(project => project.id === props.modelValue))
const selectedLabel = computed(() => selectedProject.value?.name ?? (props.modelValue ? t('meetingsFilters.selectedProject') : ''))
const options = computed(() => {
  const search = projectSearch.value.trim().toLocaleLowerCase()
  const available = (projectQuery.data.value ?? []).filter(project => !search || project.name.toLocaleLowerCase().includes(search))
  if (!props.modelValue || available.some(project => project.id === props.modelValue)) return available
  return selectedProject.value ? [selectedProject.value, ...available] : [{ id: props.modelValue, name: selectedLabel.value }, ...available]
})
// "All projects" is not a match for a typed search, so a search nothing matches leaves the menu empty and says so.
const items = computed(() => [
  ...(projectSearch.value.trim() ? [] : [{ label: t('meetingsFilters.allProjects'), value: 'all' }]),
  ...options.value.map(project => ({ label: project.name, value: String(project.id) })),
])

watch(selectedLabel, value => emit('resolved-name', value), { immediate: true })

function selectProject(value: unknown) {
  const raw = String(value)
  emit('update:modelValue', raw === 'all' ? undefined : Number(raw))
}
</script>

<template>
  <UFormField v-if="canReadProjects && id && !hideLabel" :label="label || t('meetingsFilters.project')" class="min-w-0">
    <USelectMenu
      :id="id"
      v-model:search-term="projectSearch"
      :model-value="modelValue ? String(modelValue) : 'all'"
      :items="items"
      :ignore-filter="true"
      value-key="value"
      class="w-full min-w-0"
      :loading="projectQuery.isLoading.value"
      :disabled="!hydrated || disabled"
      :placeholder="t('meetingsFilters.allProjects')"
      :search-input="{ placeholder: t('meetingsFilters.projectSearch') }"
      :aria-label="t('meetingsFilters.project')"
      @update:model-value="selectProject"
    >
      <template v-if="projectQuery.isLoading.value || projectQuery.error.value" #content-bottom>
        <div class="border-t border-default px-2.5 py-2">
          <span v-if="projectQuery.isLoading.value" class="text-xs text-muted" role="status">{{ t('meetingsFilters.projectsLoading') }}</span>
          <div v-else-if="projectQuery.error.value" class="flex items-center justify-between gap-2 text-xs text-error" role="alert">
            <span>{{ t('meetingsFilters.projectsError') }}</span>
            <UButton type="button" color="neutral" variant="outline" size="xs" :disabled="!hydrated || disabled" :label="t('meetingsFilters.retry')" data-testid="meeting-project-retry" @click="projectQuery.refetch()" />
          </div>
        </div>
      </template>
      <template #empty>
        <span class="text-xs text-muted">{{ t('meetingsFilters.noProjects') }}</span>
      </template>
    </USelectMenu>
  </UFormField>
  <div v-else-if="canReadProjects" class="grid min-w-0">
    <USelectMenu
      :id="id"
      v-model:search-term="projectSearch"
      :model-value="modelValue ? String(modelValue) : 'all'"
      :items="items"
      :ignore-filter="true"
      value-key="value"
      class="w-full min-w-0"
      :loading="projectQuery.isLoading.value"
      :disabled="!hydrated || disabled"
      :placeholder="t('meetingsFilters.allProjects')"
      :search-input="{ placeholder: t('meetingsFilters.projectSearch') }"
      :aria-label="t('meetingsFilters.project')"
      @update:model-value="selectProject"
    >
      <!-- Loading and error answers stay inside #content-bottom so they remain reachable even while the default "all" option is present. -->
      <template v-if="projectQuery.isLoading.value || projectQuery.error.value" #content-bottom>
        <div class="border-t border-default px-2.5 py-2">
          <span v-if="projectQuery.isLoading.value" class="text-xs text-muted" role="status">{{ t('meetingsFilters.projectsLoading') }}</span>
          <div v-else-if="projectQuery.error.value" class="flex items-center justify-between gap-2 text-xs text-error" role="alert">
            <span>{{ t('meetingsFilters.projectsError') }}</span>
            <UButton type="button" color="neutral" variant="outline" size="xs" :disabled="!hydrated || disabled" :label="t('meetingsFilters.retry')" data-testid="meeting-project-retry" @click="projectQuery.refetch()" />
          </div>
        </div>
      </template>
      <template #empty>
        <span class="text-xs text-muted">{{ t('meetingsFilters.noProjects') }}</span>
      </template>
    </USelectMenu>
  </div>
</template>
