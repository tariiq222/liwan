<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { TelephonyBusinessHoursSchema, TelephonyExtensionListSchema, TelephonyIvrSchema, TelephonyLineListSchema, TelephonyPromptListSchema, TelephonyQueueListSchema, type TelephonyIvr } from '@liwan/contracts'
import { hasFeature } from '@/modules/registry'
import { emptyIvr } from '@/composables/telephony/ivrRouting'
import { useIvrWorkspace } from '@/composables/telephony/useIvrWorkspace'
import { TELEPHONY_LINES_KEY, TELEPHONY_EXTENSIONS_KEY } from '@/composables/telephony/linePresentation'
import { TELEPHONY_QUEUES_KEY } from '@/composables/telephony/queuePresentation'
import { extensionItems } from '@/composables/telephony/destinationDraft'
import TelephonyIvrEditor from '@/components/telephony/TelephonyIvrEditor.vue'
import TelephonyPromptManager from '@/components/telephony/TelephonyPromptManager.vue'

const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const { $api } = useApi()
const hydrated = useHydrated()
const queryClient = useQueryClient()
const allowed = computed(() => can('telephony.manage') && hasFeature(me.value, 'telephony.ivr'))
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
const writable = computed(() => hydrated.value && allowed.value && ready.value)
const { draft, state, locked, denied, canActivate, activating, activationError, save, reload, activate, revert } = useIvrWorkspace({
  source: () => source.value,
  writable,
  persist: body => $api('/api/v1/telephony/ivr', { method: 'PUT', body, schema: TelephonyIvrSchema }),
  publish: body => $api('/api/v1/telephony/ivr/activate', { method: 'POST', body, schema: TelephonyIvrSchema }),
  adopt: value => queryClient.setQueryData(ivrKey, value),
  reload: async () => { const result = await settings.refetch(); if (result.isError || !result.data) throw result.error; return result.data },
})
const extensionOptions = computed(() => extensionItems(extensions.data.value?.items ?? [], []))
const queueOptions = computed(() => (queues.data.value?.items ?? []).filter(queue => queue.active).map(queue => ({ value: String(queue.id), label: `${queue.number} · ${queue.name}` })))
const confirming = ref(false)
watch([() => state.value.dirty, () => state.value.conflict, () => source.value.revision], () => { confirming.value = false })
const promptManager = ref<InstanceType<typeof TelephonyPromptManager> | null>(null)
async function preview(id: number) {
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
  <SharedSettingsPage>
    <SharedPageHeader :title="t('telephony.ivr.title')" back-to="/settings/apps/telephony#ivr" :back-label="t('telephony.title')" />
    <SharedForbiddenState v-if="!allowed || denied" :description="t('errors.forbidden')" />
    <SharedPageState v-else :loading="!ready && !loadError" :error="loadError" @retry="retry">
      <template v-if="ready">
        <SharedUnsavedChanges :dirty="state.dirty || state.saving" />
        <UAlert v-if="stale" color="warning" variant="subtle" :description="t('telephony.ivr.refreshFailed')"><template #actions><UButton type="button" color="neutral" variant="outline" :label="t('telephony.ivr.retry')" :disabled="!hydrated" @click="retry" /></template></UAlert>
        <UAlert v-if="state.message" role="alert" color="error" variant="subtle" :description="state.message" />
        <UAlert v-if="state.conflict" role="alert" color="warning" variant="subtle" :description="t('app.settingsConflict')"><template #actions><UButton type="button" color="neutral" variant="outline" :label="t('app.reloadCurrent')" :disabled="!hydrated || state.reloading" @click="reload" /></template></UAlert>
        <UAlert v-if="state.reloadFailed" role="alert" color="error" variant="subtle" :description="t('app.reloadFailed')" />
        <TelephonyIvrEditor v-model="draft" :active="source.active" :lines="lines.data.value?.items ?? []" :hours="hours.data.value" :prompts="prompts.data.value?.items ?? []" :extensions="extensionOptions" :queues="queueOptions" :disabled="locked" @preview="preview" />
        <SharedRecordSection variant="panel" :title="t('telephony.ivr.activation')" :description="t('telephony.ivr.activationHint')">
          <div class="grid gap-(--liwan-gap-card)">
            <UAlert :color="source.pending ? 'warning' : 'neutral'" variant="subtle" role="status" :title="t(source.pending ? 'telephony.ivr.pending' : 'telephony.ivr.active')" :description="t('telephony.ivr.revision', { revision: source.revision })" />
            <p class="text-sm text-muted">{{ t('telephony.ivr.limits') }}</p>
            <ul v-if="source.draft.menus.length" class="list-inside list-disc text-sm"><li v-for="menu in source.draft.menus" :key="menu.key">{{ t('telephony.ivr.reviewMenu', { name: menu.name, prompt: prompts.data.value?.items.find(prompt => prompt.id === menu.promptId)?.name ?? t('telephony.ivr.unassigned'), timeout: menu.timeoutSeconds, attempts: menu.attempts }) }}</li></ul>
            <p v-else class="text-sm">{{ t('telephony.ivr.emptyActivation') }}</p>
            <UAlert v-if="activationError" role="alert" color="error" variant="subtle" :title="t('telephony.ivr.activationFailed')" :description="activationError" />
            <div class="flex flex-wrap justify-end gap-2">
              <UButton type="button" color="neutral" variant="outline" :label="t('app.revert')" :disabled="locked || !state.dirty" @click="revert" />
              <UButton type="button" color="neutral" variant="outline" :label="t('telephony.ivr.saveDraft')" :loading="state.saving" :disabled="locked || !state.dirty" data-testid="ivr-save" @click="save" />
              <UButton type="button" icon="i-lucide-check" :label="t(source.pending ? 'telephony.ivr.retryActivation' : 'telephony.ivr.activate')" :loading="activating" :disabled="!canActivate" data-testid="ivr-activate" @click="confirming = true" />
            </div>
            <p v-if="state.dirty" class="text-xs text-muted">{{ t('telephony.ivr.saveFirst') }}</p>
            <SharedInlineConfirm v-if="confirming" :title="t('telephony.ivr.confirmTitle')" :description="t('telephony.ivr.confirmHint')" :confirm-label="t('telephony.ivr.activate')" :pending="activating" @confirm="confirmActivation" @cancel="confirming = false" />
          </div>
        </SharedRecordSection>
        <TelephonyPromptManager ref="promptManager" :prompts="prompts.data.value?.items ?? []" :configs="[draft, source.draft, source.active]" :disabled="locked" @changed="prompts.refetch()" />
      </template>
    </SharedPageState>
  </SharedSettingsPage>
</template>
