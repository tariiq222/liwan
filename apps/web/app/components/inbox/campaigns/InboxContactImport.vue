<script setup lang="ts">
import { InboxContactImportSchema, type InboxContactImportResult } from '@liwan/contracts'
import { fileToBase64 } from '@/utils/attachmentFile'
import { useInboxTags } from '@/composables/inbox/useInbox'
import { useImportInboxContacts } from '@/composables/inbox/useInboxCampaigns'

// Brings customers in from a CSV (UTF-8, a `phone` column, optional `name` and `tags` separated by `;`). Every row can also
// receive tags chosen here, and the whole import is recorded either as unknown consent or as opted in with its proof.
// An import never overrides an opt-out the customer made.
const MAX_BYTES = 2 * 1024 * 1024
const CONSENT_PRESETS = ['website', 'branch', 'invoice', 'whatsapp', 'event', 'other'] as const
type ConsentPreset = (typeof CONSENT_PRESETS)[number]
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { mutate: run, isPending } = useImportInboxContacts()
const tags = useInboxTags()
const file = ref<File | null>(null)
const tagIds = ref<number[]>([])
const consent = ref<'unknown' | 'opted_in'>('unknown')
const consentSource = ref<ConsentPreset | undefined>(undefined)
const customNote = ref('')
const error = ref('')
const result = ref<InboxContactImportResult | null>(null)
const attempted = ref(false)
const tagItems = computed(() => tags.data.value?.items ?? [])
const consentItems = computed(() => (['unknown', 'opted_in'] as const).map(value => ({ value, label: t(`inbox.campaigns.import.consent.${value}`), description: t(`inbox.campaigns.import.consentHint.${value}`) })))
const consentSourceItems = computed(() => CONSENT_PRESETS.map(value => ({ value, label: t(`inbox.campaigns.import.notePresets.${value}`) })))
const resolvedConsentNote = computed(() => (!consentSource.value ? '' : consentSource.value === 'other' ? customNote.value.trim() : t(`inbox.campaigns.import.notePresets.${consentSource.value}`)))
const noteError = computed(() => attempted.value && consent.value === 'opted_in' && !resolvedConsentNote.value ? t('inbox.campaigns.import.noteRequired') : undefined)
watch([consent, consentSource], () => { attempted.value = false })

function pick(event: Event) {
  const input = event.target as HTMLInputElement
  const picked = input.files?.[0] ?? null
  input.value = ''
  error.value = ''
  result.value = null
  if (picked && picked.size > MAX_BYTES) {
    error.value = t('inbox.campaigns.import.tooLarge')
    file.value = null
    return
  }
  file.value = picked
}

async function submit() {
  attempted.value = true
  error.value = ''
  if (!hydrated.value || isPending.value || !file.value) return
  const body = { name: file.value.name, data: await fileToBase64(file.value), tag_ids: tagIds.value, consent: consent.value, ...(consent.value === 'opted_in' ? { consent_note: resolvedConsentNote.value } : {}) }
  if (!InboxContactImportSchema.safeParse(body).success) return
  run(body, {
    onSuccess: (done) => {
      result.value = done
      file.value = null
      consentSource.value = undefined
      customNote.value = ''
      attempted.value = false
      toast.add({ title: t('inbox.campaigns.import.done', { created: done.created, updated: done.updated }), color: 'success' })
    },
    onError: e => { error.value = e instanceof Error ? e.message : t('errors.generic') },
  })
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('inbox.campaigns.import.title')" :description="t('inbox.campaigns.import.description')" data-testid="inbox-contact-import">
    <form class="flex flex-col" novalidate @submit.prevent="submit">
      <div class="liwan-setting-rows">
        <div class="liwan-card-grid">
          <div class="flex flex-col justify-between gap-3 rounded-control border-[1.5px] border-dashed border-accented bg-elevated/40 p-4">
            <div class="flex min-w-0 items-start gap-3">
              <span class="grid size-10 shrink-0 place-items-center rounded-control bg-default text-(--app-accent-text,var(--ui-primary)) ring-1 ring-default" aria-hidden="true">
                <UIcon name="i-lucide-file-spreadsheet" class="size-5" />
              </span>
              <div class="min-w-0 flex-1">
                <p class="text-sm font-semibold text-highlighted">{{ t('inbox.campaigns.import.file') }} <span class="text-error" aria-hidden="true">*</span></p>
                <p class="mt-0.5 text-xs leading-5 text-muted">{{ t('inbox.campaigns.import.fileHint') }}</p>
              </div>
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <SharedFileField accept=".csv,text/csv" :label="t('inbox.campaigns.import.choose')" :show-file-name="false" :disabled="!hydrated || isPending" data-testid="inbox-import-file" @change="pick" />
              <span v-if="file" class="inline-flex max-w-full items-center gap-1.5 rounded-inner bg-default py-1 ps-2.5 pe-1 text-xs font-medium text-highlighted ring-1 ring-default" data-testid="inbox-import-name">
                <UIcon name="i-lucide-check-circle-2" class="size-3.5 shrink-0 text-(--app-accent-text,var(--ui-primary))" aria-hidden="true" />
                <bdi class="truncate">{{ file.name }}</bdi>
                <UButton type="button" size="xs" square color="neutral" variant="ghost" icon="i-lucide-x" :aria-label="t('nav.panel.close')" @click="file = null" />
              </span>
            </div>
          </div>
          <div class="flex flex-col justify-between gap-3 rounded-control bg-elevated/35 p-4 ring-1 ring-default">
            <div class="flex min-w-0 items-start gap-3">
              <span class="grid size-10 shrink-0 place-items-center rounded-control bg-default text-muted ring-1 ring-default" aria-hidden="true">
                <UIcon name="i-lucide-tags" class="size-5" />
              </span>
              <div class="min-w-0 flex-1">
                <p class="text-sm font-semibold text-highlighted">{{ t('inbox.campaigns.import.tags') }}</p>
                <p class="mt-0.5 text-xs leading-5 text-muted">{{ t('inbox.campaigns.import.tagsHint') }}</p>
              </div>
            </div>
            <USelectMenu v-model="tagIds" multiple value-key="id" label-key="name" :items="tagItems" class="w-full" :disabled="!hydrated || isPending" :placeholder="t('inbox.campaigns.import.noTags')" :aria-label="t('inbox.campaigns.import.tags')" />
          </div>
        </div>
        <SharedSettingRow stacked :label="t('inbox.campaigns.import.consentLabel')">
          <URadioGroup v-model="consent" :items="consentItems" variant="card" :ui="{ fieldset: 'liwan-card-grid' }" :disabled="!hydrated || isPending" data-testid="inbox-import-consent" />
        </SharedSettingRow>
        <SharedSettingRow v-if="consent === 'opted_in'" :label="t('inbox.campaigns.import.note')" :description="t('inbox.campaigns.import.noteHint')">
          <UFormField :error="noteError" required class="w-full sm:w-80">
            <USelect v-model="consentSource" :items="consentSourceItems" value-key="value" label-key="label" class="w-full" :placeholder="t('inbox.campaigns.import.notePlaceholder')" :aria-label="t('inbox.campaigns.import.note')" :disabled="!hydrated || isPending" data-testid="inbox-import-note-source" />
            <UInput v-if="consentSource === 'other'" v-model="customNote" class="mt-2 w-full" maxlength="256" :placeholder="t('inbox.campaigns.import.noteCustomPlaceholder')" :aria-label="t('inbox.campaigns.import.note')" :disabled="!hydrated || isPending" data-testid="inbox-import-note" />
          </UFormField>
        </SharedSettingRow>
      </div>
      <UAlert v-if="error" color="error" variant="subtle" icon="i-lucide-circle-alert" :description="error" class="mt-4" role="alert" data-testid="inbox-import-error" />
      <div class="liwan-form-footer mt-5 justify-end">
        <UButton type="submit" icon="i-lucide-upload" :disabled="!hydrated || !file" :loading="isPending" :label="t('inbox.campaigns.import.submit')" data-testid="inbox-import-submit" />
      </div>
    </form>
    <div v-if="result" class="mt-5 flex flex-col gap-3 border-t border-default pt-5" role="status" data-testid="inbox-import-result">
      <div class="grid grid-cols-3 gap-(--liwan-gap-card)">
        <SharedMetricTile density="compact" :label="t('inbox.campaigns.import.created')" :value="result.created" tone="success" />
        <SharedMetricTile density="compact" :label="t('inbox.campaigns.import.updated')" :value="result.updated" />
        <SharedMetricTile density="compact" :label="t('inbox.campaigns.import.skipped')" :value="result.skipped" :tone="result.skipped ? 'warning' : 'neutral'" />
      </div>
      <div v-if="result.errors.length">
        <h3 class="text-sm font-semibold text-highlighted">{{ t('inbox.campaigns.import.errors') }}</h3>
        <ul class="mt-1 flex flex-col gap-1 text-sm" data-testid="inbox-import-errors">
          <li v-for="item in result.errors" :key="item.line" class="flex gap-2"><span class="shrink-0 text-muted">{{ t('inbox.campaigns.import.line', { line: item.line }) }}</span><span>{{ item.message }}</span></li>
        </ul>
      </div>
    </div>
  </SharedRecordSection>
</template>
