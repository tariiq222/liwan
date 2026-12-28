<script setup lang="ts">
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import AppointmentResourcesList from '@/components/appointments/AppointmentResourcesList.vue'
import { useAppointmentResourceMutation } from '@/composables/appointments/useAppointmentResources'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const hydrated = useHydrated()
const canManage = computed(() => can('appointments.bookings.manage'))
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/appointments/resources', ['/appointments/resources', '/appointments']))

const mutation = useAppointmentResourceMutation()
const name = ref('')
const submitted = ref(false)
const saved = ref(false)
const failure = ref<string | null>(null)
const formEl = ref<HTMLFormElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)
const pending = computed(() => mutation.isPending.value)

const nameError = computed(() => !name.value.trim() ? t('appointments.resources.form.nameRequired') : undefined)
const summaryErrors = computed<ErrorSummaryItem[]>(() => submitted.value && nameError.value ? [{ field: 'resource-name', message: nameError.value }] : [])
const dirty = computed(() => !saved.value && Boolean(name.value.trim()))

async function submit() {
  submitted.value = true
  if (!hydrated.value || pending.value) return
  if (summaryErrors.value.length) {
    await nextTick()
    if (formEl.value) focusFormField(formEl.value, 'resource-name')
    else summaryRef.value?.focus()
    return
  }
  failure.value = null
  try {
    await mutation.mutateAsync({ action: 'create', body: { name: name.value.trim() } })
    saved.value = true
    await navigateTo(backTo.value, { replace: true })
  } catch (cause) {
    failure.value = cause instanceof Error ? cause.message : t('errors.generic')
  }
}
</script>

<template>
  <SharedListPage :title="t('appointments.resources.title')" hide-header>
    <AppointmentResourcesList background />
  </SharedListPage>
  <SharedActionModal size="md" :title="t('appointments.resources.new')" :back-to="backTo">
    <SharedForbiddenState v-if="!canManage" :description="t('errors.pageForbidden')" />
    <template v-else>
      <SharedUnsavedChanges :dirty="dirty" />
      <form ref="formEl" class="liwan-form" novalidate data-testid="appointment-resource-form" @submit.prevent="submit">
        <SharedErrorSummary ref="summaryRef" :title="t('appointments.form.errorSummary')" :errors="summaryErrors" />
        <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="appointment-resource-error" />
        <SharedFormSection :title="t('appointments.resources.form.section')">
          <SharedFormField :label="t('appointments.resources.form.name')" name="resource-name" required :error="nameError" :submitted="submitted" class="liwan-span-full">
            <UInput v-model="name" class="w-full" :placeholder="t('appointments.resources.form.namePlaceholder')" :disabled="!hydrated || pending" data-testid="appointment-resource-name" />
          </SharedFormField>
        </SharedFormSection>
        <SharedFormActions>
          <div class="ms-auto flex flex-wrap items-center gap-2">
            <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="pending" :label="t('app.cancel')" />
            <UButton type="submit" icon="i-lucide-plus" :disabled="!hydrated || pending" :loading="pending" :label="t('appointments.resources.form.create')" data-testid="appointment-resource-submit" />
          </div>
        </SharedFormActions>
      </form>
    </template>
  </SharedActionModal>
</template>
