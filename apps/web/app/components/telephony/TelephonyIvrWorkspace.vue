<script setup lang="ts">
import { nextTick } from 'vue'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { TelephonyBusinessHoursSchema, TelephonyExtensionListSchema, TelephonyIvrSchema, TelephonyLineListSchema, TelephonyPromptListSchema, TelephonyQueueListSchema, type TelephonyIvr } from '@liwan/contracts'
import { hasFeature } from '@/modules/registry'
import { emptyIvr } from '@/composables/telephony/ivrRouting'
import { useIvrWorkspace } from '@/composables/telephony/useIvrWorkspace'
import { TELEPHONY_LINES_KEY, TELEPHONY_EXTENSIONS_KEY } from '@/composables/telephony/linePresentation'
import { TELEPHONY_QUEUES_KEY } from '@/composables/telephony/queuePresentation'
import { extensionItems } from '@/composables/telephony/destinationDraft'
import TelephonyIvrEditor from '@/components/telephony/TelephonyIvrEditor.vue'
import TelephonyIvrReview from './TelephonyIvrReview.vue'
import TelephonyPromptManager from '@/components/telephony/TelephonyPromptManager.vue'

const { t } = useI18n()
const { can, canView } = useAccess()
const { me } = useMe()
const { $api } = useApi()
const hydrated = useHydrated()
const queryClient = useQueryClient()
const allowed = computed(() => canView('telephony.manage') && hasFeature(me.value, 'telephony.ivr'))
const manage = computed(() => can('telephony.manage'))
const queueAllowed = computed(() => allowed.value && hasFeature(me.value, 'telephony.queues'))
const ivrKey = ['telephony', 'ivr'] as const
const promptKey = ['telephony', 'prompts'] as const
const settings = useQuery({ queryKey: ivrKey, enabled: allowed, queryFn: ({ signal }) => $api('/api/v1/telephony/ivr', { schema: TelephonyIvrSchema, signal }), refetchInterval: query => query.state.data?.pending ? 2500 : false })
const prompts = useQuery({ queryKey: promptKey, enabled: allowed, queryFn: ({ signal }) => $api('/api/v1/telephony/prompts', { schema: TelephonyPromptListSchema, signal }) })
const lines = useQuery({ queryKey: TELEPHONY_LINES_KEY, enabled: allowed, queryFn: ({ signal }) => $api('/api/v1/telephony/lines', { schema: TelephonyLineListSchema, signal }) })
const hours = useQuery({ queryKey: ['telephony', 'business-hours'], enabled: allowed, queryFn: ({ signal }) => $api('/api/v1/telephony/business-hours', { schema: TelephonyBusinessHoursSchema, signal }) })
const extensions = useQuery({ queryKey: TELEPHONY_EXTENSIONS_KEY, enabled: allowed, queryFn: ({ signal }) => $api('/api/v1/telephony/extensions', { schema: TelephonyExtensionListSchema, signal }) })
const queues = useQuery({ queryKey: TELEPHONY_QUEUES_KEY, enabled: queueAllowed, queryFn: ({ signal }) => $api('/api/v1/telephony/queues', { schema: TelephonyQueueListSchema, signal }) })
const sources = computed(() => [settings, prompts, lines, hours, extensions, ...(queueAllowed.value ? [queues] : [])])
const ready = computed(() => sources.value.every(query => query.data.value !== undefined))
const loadError = computed(() => ready.value ? null : sources.value.find(query => query.error.value)?.error.value)
const stale = computed(() => ready.value && sources.value.some(query => query.isError.value))
const unread: TelephonyIvr = { revision: 0, draft: emptyIvr(), active: emptyIvr(), pending: false }
const source = computed(() => settings.data.value ?? unread)
const writable = computed(() => hydrated.value && allowed.value && manage.value && ready.value)
const { draft, valid, state, locked, denied, canActivate, activating, activationError, save, reload, activate, revert } = useIvrWorkspace({
  source: () => source.value,
  writable,
  persist: body => $api('/api/v1/telephony/ivr', { method: 'PUT', body, schema: TelephonyIvrSchema }),
  publish: body => $api('/api/v1/telephony/ivr/activate', { method: 'POST', body, schema: TelephonyIvrSchema }),
  adopt: value => queryClient.setQueryData(ivrKey, value),
  reload: async () => { const result = await settings.refetch(); if (result.isError || !result.data) throw result.error; return result.data },
})
const extensionOptions = computed(() => extensionItems(extensions.data.value?.items ?? [], []))
const queueOptions = computed(() => (queues.data.value?.items ?? []).filter(queue => queue.active).map(queue => ({ value: String(queue.id), label: `${queue.number} · ${queue.name}` })))
const currentTab = ref('routing')
const workspaceTabs = computed(() => [
  { value: 'routing', label: t('telephony.ivr.routingTab'), icon: 'i-lucide-workflow', disabled: !hydrated.value },
  { value: 'simulator', label: t('telephony.ivr.simulatorTab'), icon: 'i-lucide-play', disabled: !hydrated.value },
  { value: 'prompts', label: t('telephony.ivr.promptsTab'), icon: 'i-lucide-audio-lines', disabled: !hydrated.value },
  { value: 'review', label: t('telephony.ivr.reviewTab'), icon: 'i-lucide-list-checks', disabled: !hydrated.value },
])
const draftDiffers = computed(() => JSON.stringify(source.value.draft) !== JSON.stringify(source.value.active))
const publicationStatus = computed(() => state.value.dirty ? 'unsaved' : source.value.pending ? 'pendingShort' : draftDiffers.value ? 'savedNotActive' : source.value.active.bindings.length ? 'activeShort' : 'directStatus')
const confirming = ref(false)
watch([() => state.value.dirty, () => state.value.conflict, () => source.value.revision], () => { confirming.value = false })
const promptManager = ref<InstanceType<typeof TelephonyPromptManager> | null>(null)
async function preview(id: number) {
  currentTab.value = 'prompts'
  await nextTick()
  await promptManager.value?.listen(id)
  document.getElementById('prompts')?.scrollIntoView({ block: 'start', behavior: 'auto' })
}
function retry() { if (hydrated.value) for (const query of sources.value) void query.refetch() }
async function confirmActivation() {
  confirming.value = false
  await activate()
  if (activationError.value && !state.value.conflict) void settings.refetch()
}
</script>

<template>
  <div class="grid min-w-0 gap-(--liwan-gap-section)">
    <SharedPageHeader :title="t('telephony.ivr.title')" icon="i-lucide-workflow" :description="t('telephony.ivr.entryHint')" back-to="/settings/apps/telephony#ivr" :back-label="t('telephony.title')" />
    <SharedForbiddenState v-if="!allowed || denied" :description="t('errors.forbidden')" />
    <SharedPageState v-else :loading="!ready && !loadError" :error="loadError" @retry="retry">
      <template v-if="ready">
        <SharedUnsavedChanges :dirty="state.dirty || state.saving" />
        <SharedSubCard class="sticky top-0 z-10 bg-default" data-testid="ivr-publication-bar">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex min-w-0 flex-wrap items-center gap-2">
              <UIcon :name="state.dirty || source.pending || draftDiffers ? 'i-lucide-clock-3' : 'i-lucide-circle-check'" class="size-5 shrink-0" :class="state.dirty || source.pending || draftDiffers ? 'text-warning' : 'text-muted'" />
              <span class="text-sm font-medium">{{ t(`telephony.ivr.${publicationStatus}`) }}</span>
              <span class="text-xs text-muted">{{ t('telephony.ivr.revision', { revision: source.revision }) }}</span>

            </div>
            <div v-if="manage" class="grid w-full grid-cols-3 gap-2 sm:flex sm:w-auto sm:flex-wrap sm:items-center">
              <UButton type="button" color="neutral" variant="ghost" class="min-h-11 justify-center sm:min-h-0" :label="t('telephony.ivr.revertShort')" :aria-label="t('app.revert')" :disabled="locked || !state.dirty" @click="revert" />
              <UButton type="button" color="neutral" variant="outline" class="min-h-11 justify-center sm:min-h-0" icon="i-lucide-save" :label="t('telephony.ivr.saveShort')" :aria-label="t('telephony.ivr.saveDraft')" :loading="state.saving" :disabled="locked || !state.dirty || !valid" data-testid="ivr-save" @click="save" />
              <UButton type="button" class="min-h-11 justify-center sm:min-h-0" icon="i-lucide-check" :label="t('telephony.ivr.activateShort')" :aria-label="t(source.pending ? 'telephony.ivr.retryActivation' : 'telephony.ivr.activate')" :loading="activating" :disabled="!canActivate" data-testid="ivr-activate" @click="confirming = true" />
            </div>
          </div>
          <p v-if="state.dirty && !state.conflict" class="mt-2 text-xs text-muted">{{ t('telephony.ivr.saveFirst') }}</p>
          <SharedInlineConfirm v-if="confirming" color="primary" class="mt-4" :title="t('telephony.ivr.confirmTitle')" :description="t('telephony.ivr.confirmHint')" :confirm-label="t('telephony.ivr.activate')" :pending="activating" @confirm="confirmActivation" @cancel="confirming = false">
            <div class="mt-4 max-h-64 overflow-auto"><TelephonyIvrReview :config="source.draft" :prompts="prompts.data.value?.items ?? []" :extensions="extensionOptions" :queues="queueOptions" /></div>
            <UButton type="button" color="neutral" variant="link" :label="t('telephony.ivr.compareVersions')" @click="currentTab = 'review'; confirming = false" />
          </SharedInlineConfirm>
        </SharedSubCard>
        <UAlert v-if="stale" color="warning" variant="subtle" :description="t('telephony.ivr.refreshFailed')"><template #actions><UButton type="button" color="neutral" variant="outline" :label="t('telephony.ivr.retry')" :disabled="!hydrated" @click="retry" /></template></UAlert>
        <UAlert v-if="state.message && !state.conflict" role="alert" color="error" variant="subtle" :description="state.message" />
        <UAlert v-if="state.conflict" role="alert" color="warning" variant="subtle" :description="t('app.settingsConflict')"><template #actions><UButton type="button" color="neutral" variant="outline" :label="t('app.reloadCurrent')" :disabled="!hydrated || state.reloading" @click="reload" /></template></UAlert>
        <UAlert v-if="state.reloadFailed" role="alert" color="error" variant="subtle" :description="t('app.reloadFailed')" />
        <UAlert v-if="activationError && !state.conflict" role="alert" color="error" variant="subtle" :title="t('telephony.ivr.activationFailed')" :description="activationError" />
        <div class="min-w-0"><UTabs v-model="currentTab" :items="workspaceTabs" :content="false" :ui="{ list: 'w-full', trigger: 'flex-1 min-w-0 px-2', leadingIcon: 'hidden sm:block', label: 'whitespace-nowrap' }" data-testid="ivr-workspace-tabs" /></div>
        <TelephonyIvrEditor v-show="currentTab === 'routing' || currentTab === 'simulator'" :view="currentTab === 'simulator' ? 'simulator' : 'routing'" v-model="draft" :active="source.active" :lines="lines.data.value?.items ?? []" :hours="hours.data.value" :prompts="prompts.data.value?.items ?? []" :extensions="extensionOptions" :queues="queueOptions" :disabled="locked" :readonly="!manage" @preview="preview" @routing="currentTab = 'routing'" />
        <div v-show="currentTab === 'review'" class="grid items-start gap-(--liwan-gap-card) lg:grid-cols-2">
          <SharedRecordSection variant="panel" :title="t('telephony.ivr.savedDraft')" :description="t('telephony.ivr.savedDraftHint')"><TelephonyIvrReview :config="source.draft" :prompts="prompts.data.value?.items ?? []" :extensions="extensionOptions" :queues="queueOptions" /></SharedRecordSection>
          <SharedRecordSection variant="panel" :title="t('telephony.ivr.currentActive')" :description="t('telephony.ivr.currentActiveHint')"><TelephonyIvrReview :config="source.active" :prompts="prompts.data.value?.items ?? []" :extensions="extensionOptions" :queues="queueOptions" /></SharedRecordSection>
        </div>
        <TelephonyPromptManager v-show="currentTab === 'prompts'" ref="promptManager" :prompts="prompts.data.value?.items ?? []" :configs="[draft, source.draft, source.active]" :disabled="locked" :readonly="!manage" @changed="prompts.refetch()" />
      </template>
    </SharedPageState>
  </div>
</template>
