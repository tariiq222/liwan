<script setup lang="ts">
import type { IntegrationSite, IntegrationSiteWithValue } from '@liwan/contracts'
import { useQueryClient } from '@tanstack/vue-query'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { ApiError } from '@/composables/useApi'
import { integrationSiteKeys, useDeleteIntegrationSite, useIntegrationSiteComponents, useIntegrationSiteWriting, useRotateIntegrationSite, useUpdateIntegrationSite } from '@/composables/useIntegrationSites'
import { serverFieldFor } from '@/utils/integrationKeys'
import { integrationSiteKeyPrefixLabel, integrationSiteSnippet, isStaleSite, SITE_CONNECTION_FIELD, siteDraftOf, siteErrorText, siteUpdateBodyFor, type IntegrationSiteComponentDraft } from '@/utils/integrationSites'
import IntegrationKeyValueReveal from './IntegrationKeyValueReveal.vue'
import IntegrationSiteComponents from './IntegrationSiteComponents.vue'
import IntegrationSiteSettingsFields from './IntegrationSiteSettingsFields.vue'

// The body of a website's page: its state with the actions on it (switch off or on, replace the key, delete), its
// settings, what it can do and the connection details for whoever builds the site. A replaced key value shows once,
// from this component's state only.
const FORM_FIELDS: ReadonlySet<string> = new Set(['name', 'allowed_origins', SITE_CONNECTION_FIELD, 'visitor_limit_per_minute', 'rate_limit_per_minute'])
/** `keptForReading`: the company no longer has websites, and the page says that this is why nothing can be changed. */
const props = defineProps<{ site: IntegrationSite; canManage: boolean; keptForReading?: boolean }>()
const emit = defineEmits<{ deleted: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const qc = useQueryClient()
const update = useUpdateIntegrationSite()
const rotate = useRotateIntegrationSite()
const remove = useDeleteIntegrationSite()
const clipboard = useClipboard({ copiedDuring: 2000 })
const idBase = useId()

const definitions = useIntegrationSiteComponents()
const writing = useIntegrationSiteWriting()
const locked = computed(() => !hydrated.value || !props.canManage || writing.value)
const failure = ref('')
const fieldErrors = ref<Record<string, string>>({})
const confirming = ref<'rotate' | 'delete' | null>(null)
const revealed = ref<IntegrationSiteWithValue | null>(null)

// What is edited here, a component's fields included, belongs to one record of the site: `base`. It is what a draft is
// compared with and the revision a save sends, so a save made from an old record is refused instead of overwriting.
const base = shallowRef(props.site)
const draft = ref(siteDraftOf(base.value))
const componentDrafts = ref<Record<string, IntegrationSiteComponentDraft>>({})
const stale = ref(false)
const reloading = ref(false)
const dirty = computed(() => Object.keys(componentDrafts.value).length > 0 || JSON.stringify(draft.value) !== JSON.stringify(siteDraftOf(base.value)))
const checked = computed(() => siteUpdateBodyFor(base.value, draft.value, definitions.data.value?.items ?? []))
// A draft with a refusable value stays savable, so the save shows what is wrong with it.
const changed = computed(() => 'errors' in checked.value || checked.value.body !== null)
onBeforeUnmount(() => { revealed.value = null })

// The company's own host is known in the browser only: the server render shows a placeholder, which the first client render replaces.
const origin = ref('https://your-host.example')
onMounted(() => { origin.value = window.location.origin })
const snippet = computed(() => integrationSiteSnippet({ origin: origin.value, siteKey: props.site.human_check_connection?.site_key ?? null }))

async function focusField(field: string) {
  await nextTick()
  document.getElementById(`${idBase}-${field}`)?.focus()
}

function startFrom(site: IntegrationSite) {
  // The record that was refused can come back once more: only a newer one settles the conflict.
  if (site.revision > base.value.revision) stale.value = false
  base.value = site
  draft.value = siteDraftOf(site)
  componentDrafts.value = {}
}
// A newer record replaces what nobody edited; an edited page stays on the record it was made from. The cache can still
// hand over the record before this page's own last save, which is never newer.
watch([() => props.site, dirty], () => {
  if (!dirty.value && props.site.revision >= base.value.revision) startFrom(props.site)
})
/** This page saved the site from `revision`: a draft made from the same record stays current. */
function advance(revision: number, saved: IntegrationSite) {
  if (base.value.revision === revision) base.value = saved
}

// Someone else saved first. What was typed stays until the current values are asked for.
async function showStale() {
  stale.value = true
  await focusField('reload')
}
async function reload() {
  const queryKey = integrationSiteKeys.detail(props.site.id)
  failure.value = ''
  reloading.value = true
  // A failed read leaves the old record in the cache, so what counts is whether a newer one arrived.
  await qc.invalidateQueries({ queryKey })
  reloading.value = false
  const current = qc.getQueryData<IntegrationSite>(queryKey) ?? props.site
  if (current.revision > base.value.revision) startFrom(current)
  else failure.value = t('integrations.sites.errors.reloadFailed')
}

async function run(task: () => Promise<void>) {
  if (locked.value) return
  failure.value = ''
  fieldErrors.value = {}
  try { await task() } catch (error) {
    if (isStaleSite(error)) return showStale()
    const field = error instanceof ApiError ? serverFieldFor(error.field) : null
    const text = siteErrorText(error, t)
    if (field && FORM_FIELDS.has(field)) {
      fieldErrors.value = { [field]: text }
      await focusField(field)
    } else failure.value = text
  }
}

async function showConnectionRefusal(message: string) {
  fieldErrors.value = { [SITE_CONNECTION_FIELD]: message }
  await focusField(SITE_CONNECTION_FIELD)
}

const save = () => run(async () => {
  const result = checked.value
  if ('errors' in result) {
    fieldErrors.value = Object.fromEntries(Object.entries(result.errors).map(([field, key]) => [field, t(`integrations.sites.errors.${key}`)]))
    await focusField(Object.keys(result.errors)[0] ?? 'name')
    return
  }
  if (!result.body) return
  const saved = await update.mutateAsync({ id: props.site.id, body: result.body })
  base.value = saved
  draft.value = siteDraftOf(saved)
  toast.add({ title: t('integrations.sites.record.saved'), color: 'success' })
})
const setActive = (active: boolean) => run(async () => {
  const { id, revision } = props.site
  advance(revision, await update.mutateAsync({ id, body: { revision, active } }))
  toast.add({ title: t(active ? 'integrations.sites.record.enabled' : 'integrations.sites.record.disabled'), color: 'success' })
})
const rotateKey = () => run(async () => {
  try {
    revealed.value = await rotate.mutateAsync(props.site.id)
    rotate.reset()
  } finally {
    confirming.value = null
  }
})
const deleteSite = () => run(async () => {
  try {
    await remove.mutateAsync(props.site.id)
  } finally {
    confirming.value = null
  }
  // The record is gone: a draft of it is nothing to ask about on the way out.
  startFrom(props.site)
  await nextTick()
  emit('deleted')
})

async function copySnippet() {
  await clipboard.copy(snippet.value)
  toast.add({ title: t('integrations.sites.snippet.copied'), color: 'success' })
}
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)" data-testid="integration-site-record">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert v-if="keptForReading" color="info" variant="subtle" icon="i-lucide-lock" :title="t('integrations.sites.record.keptForReading')" data-testid="integration-site-kept-for-reading" />
    <SharedRecordSection id="status" variant="panel" :title="t('integrations.sites.record.status')">
      <div class="grid gap-3 text-start">
        <div class="flex flex-wrap items-center gap-3">
          <SharedStatusBadge :tone="site.active ? 'success' : 'neutral'" :label="t(site.active ? 'integrations.sites.active' : 'integrations.sites.inactive')" data-testid="integration-site-state" />
          <code class="text-sm text-muted" dir="ltr">{{ integrationSiteKeyPrefixLabel(site.key.prefix) }}</code>
          <span class="text-sm text-muted">{{ site.key.last_used_at ? t('integrations.keys.lastUsed', { when: formatDateTime(site.key.last_used_at) }) : t('integrations.keys.neverUsed') }}</span>
        </div>
        <div v-if="canManage" class="flex flex-wrap gap-2">
          <UButton v-if="site.active" color="neutral" variant="outline" icon="i-lucide-circle-pause" :disabled="locked" :label="t('integrations.sites.record.disable')" data-testid="integration-site-disable" @click="setActive(false)" />
          <UButton v-else color="neutral" variant="outline" icon="i-lucide-circle-play" :disabled="locked" :label="t('integrations.sites.record.enable')" data-testid="integration-site-enable" @click="setActive(true)" />
          <UButton color="neutral" variant="outline" icon="i-lucide-refresh-cw" :disabled="locked || confirming !== null" :label="t('integrations.sites.record.rotate')" data-testid="integration-site-rotate" @click="confirming = 'rotate'" />
          <UButton color="error" variant="outline" icon="i-lucide-trash-2" :disabled="locked || confirming !== null" :label="t('integrations.sites.record.delete')" data-testid="integration-site-delete" @click="confirming = 'delete'" />
        </div>
        <SharedInlineConfirm
          v-if="confirming === 'rotate'"
          color="warning"
          :title="t('integrations.sites.record.confirmRotateTitle')"
          :description="t('integrations.sites.record.confirmRotateDescription')"
          :confirm-label="t('integrations.sites.record.confirmRotate')"
          :pending="rotate.isPending.value"
          @confirm="rotateKey"
          @cancel="confirming = null"
        />
        <SharedInlineConfirm
          v-if="confirming === 'delete'"
          :title="t('integrations.sites.record.confirmDeleteTitle')"
          :description="t('integrations.sites.record.confirmDeleteDescription')"
          :confirm-label="t('integrations.sites.record.confirmDelete')"
          :pending="remove.isPending.value"
          @confirm="deleteSite"
          @cancel="confirming = null"
        />
        <IntegrationKeyValueReveal v-if="revealed" :value="revealed.value" :title="t('integrations.sites.reveal.rotatedTitle', { name: revealed.site.name })" :warning="t('integrations.sites.reveal.warning')" @done="revealed = null" />
        <UAlert v-if="stale" role="alert" color="warning" variant="subtle" :title="t('integrations.sites.errors.conflict')" data-testid="integration-site-conflict">
          <template #actions>
            <UButton :id="`${idBase}-reload`" color="neutral" variant="outline" :label="t('integrations.sites.record.reload')" :loading="reloading" :disabled="reloading" data-testid="integration-site-reload" @click="reload" />
          </template>
        </UAlert>
        <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="integration-site-error" />
      </div>
    </SharedRecordSection>

    <SharedRecordSection id="settings" variant="panel" :title="t('integrations.sites.record.settings')">
      <div class="grid gap-4 text-start">
        <IntegrationSiteSettingsFields v-model="draft" :errors="fieldErrors" :id-prefix="idBase" :current="base.human_check_connection" :disabled="locked" />
        <div v-if="canManage" class="flex justify-end">
          <UButton color="primary" :disabled="locked || !changed" :loading="update.isPending.value" :label="t('integrations.sites.record.save')" data-testid="integration-site-save" @click="save" />
        </div>
      </div>
    </SharedRecordSection>

    <IntegrationSiteComponents v-model:drafts="componentDrafts" :site="base" :can-manage="canManage" @saved="site => { base = site }" @connection-refused="showConnectionRefusal" @conflict="showStale" />

    <SharedRecordSection id="snippet" variant="panel" :title="t('integrations.sites.snippet.title')" :description="t('integrations.sites.snippet.hint')">
      <div class="grid gap-3 text-start">
        <pre class="max-h-96 overflow-auto rounded-inner bg-elevated p-3 text-sm" dir="ltr" tabindex="0" :aria-label="t('integrations.sites.snippet.title')" data-testid="integration-site-snippet"><code>{{ snippet }}</code></pre>
        <div class="flex justify-end">
          <UButton color="neutral" variant="outline" icon="i-lucide-copy" :disabled="!hydrated" :label="t('integrations.sites.snippet.copy')" data-testid="integration-site-snippet-copy" @click="copySnippet" />
        </div>
      </div>
    </SharedRecordSection>
  </div>
</template>
