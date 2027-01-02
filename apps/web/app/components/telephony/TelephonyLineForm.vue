<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  TelephonyLineHostInfoSchema,
  TelephonyLineWriteSchema,
  type TelephonyLine,
  type TelephonyLineAuthMethod,
  type TelephonyLineKind,
  type TelephonyLineList,
  type TelephonyLineNumberWrite,
  type TelephonyLineWrite,
} from '@liwan/contracts'
import type { OptionCard } from '@liwan/ui/app/components/shared/form/OptionCards.vue'
import { ApiError } from '@/composables/useApi'
import {
  stripLineProvisioning,
  TELEPHONY_HOST_INFO_KEY,
  TELEPHONY_LINES_KEY,
  upsertLineInList,
} from '@/composables/telephony/linePresentation'
import { useTelephonyProvisioning } from '@/composables/telephony/useTelephonyProvisioning'
import {
  destinationDraft,
  destinationIncomplete,
  destinationWrite,
  extensionItems,
  type DestinationChoice,
  type DestinationDraft,
} from '@/composables/telephony/destinationDraft'
import {
  TELEPHONY_QUEUES_FEATURE,
  useTelephonyExtensionsQuery,
  useTelephonyQueuesQuery,
} from '@/composables/telephony/queuePresentation'
import { hasFeature } from '@/modules/registry'
import TelephonyDestinationField from './TelephonyDestinationField.vue'

/*
 * Create or edit one telephony line (SIP trunk or FXO/GSM gateway). Used inside `SharedActionModal` on
 * `/settings/apps/telephony/lines/new` and inside the full edit page `/settings/apps/telephony/lines/<id>/edit`.
 * Passwords are write-only and never stored in Liwan; mode `b` provisioning credentials returned on create are handed
 * to the transient in-memory provisioning banner and stripped before updating the vue-query cache.
 */
const VALID_KINDS = new Set<TelephonyLineKind>(['sip_trunk', 'analog_gateway', 'mobile_gateway'])
const VALID_AUTH_METHODS = new Set<TelephonyLineAuthMethod>(['credentials', 'ip'])
const FORM_FIELDS = new Set([
  'name', 'kind', 'authMethod', 'providerHost', 'providerPort', 'authUsername', 'authPassword',
  'numbers', 'callerId', 'outboundFormat', 'maxConcurrent',
])
const BASICS_FIELDS = new Set(['name', 'kind'])
const CONNECTION_FIELDS = new Set(['authMethod', 'providerHost', 'providerPort', 'authUsername', 'authPassword'])
const OUTBOUND_FIELDS = new Set(['callerId', 'outboundFormat', 'maxConcurrent'])

type TelephonyLineStep = 'basics' | 'connection' | 'numbers' | 'outbound'

interface NumberRow {
  key: number
  number: string
  followBusinessHours: boolean
  destination: DestinationDraft
}

const props = defineProps<{
  line?: TelephonyLine
  backTo: string
  activeStep?: TelephonyLineStep
}>()
const emit = defineEmits<{
  saved: [line: TelephonyLineWrite]
  next: []
  prev: []
  'error-step': [step: TelephonyLineStep]
}>()

const { t } = useI18n()
const { $api } = useApi()
const { me } = useMe()
const hydrated = useHydrated()
const queryClient = useQueryClient()
const { setProvisioning } = useTelephonyProvisioning()

const isEdit = computed(() => Boolean(props.line))
const isStepped = computed(() => props.activeStep !== undefined)

const extensionsQuery = useTelephonyExtensionsQuery()
const hoursEnabled = computed(() => hasFeature(me.value, 'telephony.ivr'))
/** Without the feature a number may keep its stored opt-in until it is switched off, never gain one. */
const storedFollowing = computed(() => new Set((props.line?.numbers ?? []).filter(entry => entry.followBusinessHours).map(entry => entry.number)))
const canFollow = (row: NumberRow) => hoursEnabled.value || storedFollowing.value.has(row.number.trim())
const queuesEnabled = computed(() => hasFeature(me.value, TELEPHONY_QUEUES_FEATURE))
const queuesQuery = useTelephonyQueuesQuery(queuesEnabled)
const hostInfoQuery = useQuery({
  queryKey: TELEPHONY_HOST_INFO_KEY,
  queryFn: ({ signal }) => $api('/api/v1/telephony/lines/host-info', { schema: TelephonyLineHostInfoSchema, signal }),
})

let nextRowKey = (props.line?.numbers.length ?? 0) + 1
const form = reactive({
  name: props.line?.name ?? '',
  kind: (props.line?.kind ?? 'sip_trunk') as TelephonyLineKind,
  authMethod: (props.line?.authMethod ?? 'credentials') as TelephonyLineAuthMethod,
  providerHost: props.line?.providerHost ?? '',
  providerPort: props.line?.providerPort ?? 5060,
  authUsername: props.line?.authUsername ?? '',
  authPassword: '',
  numbers: (props.line?.numbers ?? []).map((entry, index): NumberRow => ({
    key: index + 1,
    number: entry.number,
    followBusinessHours: entry.followBusinessHours,
    destination: destinationDraft(entry.destination),
  })),
  callerId: props.line?.callerId ?? '',
  outboundFormat: props.line?.outboundFormat ?? '',
  maxConcurrent: props.line?.maxConcurrent ?? 1,
})

const submitting = ref(false)
const saved = ref(false)
const summaryError = ref<string | null>(null)
const fieldErrors = ref<Record<string, string>>({})
const copiedIp = ref(false)
let copyTimer: ReturnType<typeof setTimeout> | undefined

onBeforeUnmount(() => {
  if (copyTimer) clearTimeout(copyTimer)
})

const isSipTrunk = computed(() => form.kind === 'sip_trunk')
const hostInfo = computed(() => hostInfoQuery.data.value ?? null)

const kindOptions = computed<OptionCard[]>(() => {
  const lockedMode = props.line?.mode ?? null
  const modeLockedReason = t('telephony.settings.lineKindModeLocked')
  return [
    {
      value: 'sip_trunk',
      label: t('telephony.settings.lineKindSipTrunk'),
      description: t('telephony.settings.lineKindSipTrunkHint'),
      disabled: lockedMode === 'b',
      disabledReason: lockedMode === 'b' ? modeLockedReason : undefined,
    },
    {
      value: 'analog_gateway',
      label: t('telephony.settings.lineKindAnalogGateway'),
      description: t('telephony.settings.lineKindAnalogGatewayHint'),
      disabled: lockedMode === 'a',
      disabledReason: lockedMode === 'a' ? modeLockedReason : undefined,
    },
    {
      value: 'mobile_gateway',
      label: t('telephony.settings.lineKindMobileGateway'),
      description: t('telephony.settings.lineKindMobileGatewayHint'),
      disabled: lockedMode === 'a',
      disabledReason: lockedMode === 'a' ? modeLockedReason : undefined,
    },
    {
      value: 'existing_pbx',
      label: t('telephony.settings.lineKindExistingPbx'),
      description: t('telephony.settings.lineKindExistingPbxHint'),
      disabled: true,
      disabledReason: t('telephony.settings.lineKindExistingPbxSoon'),
    },
  ]
})

const authMethodOptions = computed<OptionCard[]>(() => [
  { value: 'credentials', label: t('telephony.settings.lineAuthCredentials'), description: t('telephony.settings.lineAuthCredentialsHint') },
  { value: 'ip', label: t('telephony.settings.lineAuthIp'), description: t('telephony.settings.lineAuthIpHint') },
])

const extensionRows = computed(() => extensionsQuery.data.value?.items ?? [])
const storedDestinations = (props.line?.numbers ?? []).flatMap(entry => (entry.destination ? [entry.destination] : []))
const extensionOptions = computed(() => extensionItems(
  extensionRows.value,
  storedDestinations.flatMap(destination => (destination.extension ? [destination.extension] : [])),
))
const queueOptions = computed(() => {
  const items = (queuesQuery.data.value?.items ?? [])
    .filter(queue => queue.active || form.numbers.some(row => row.destination.queueId === String(queue.id)))
    .map(queue => ({ value: String(queue.id), label: `${queue.number} · ${queue.name}` }))
  const listed = new Set(items.map(item => item.value))
  for (const { queue } of storedDestinations) {
    if (!queue || listed.has(String(queue.id))) continue
    listed.add(String(queue.id))
    items.push({ value: String(queue.id), label: queue.name })
  }
  return items
})
// A number already routed to a queue keeps showing it, even on a tenant that no longer has the queues feature.
const destinationTypes = (row: NumberRow): DestinationChoice[] => (
  queuesEnabled.value || row.destination.type === 'queue' ? ['none', 'extension', 'queue'] : ['none', 'extension']
)

const snapshot = (values: typeof form) => JSON.stringify({
  name: values.name.trim(),
  kind: values.kind,
  authMethod: values.authMethod,
  providerHost: values.providerHost.trim(),
  providerPort: values.providerPort,
  authUsername: values.authUsername.trim(),
  authPassword: values.authPassword,
  numbers: values.numbers.map(row => ({ number: row.number.trim(), destination: row.destination, followBusinessHours: row.followBusinessHours && canFollow(row) })),
  callerId: values.callerId.trim(),
  outboundFormat: values.outboundFormat.trim(),
  maxConcurrent: values.maxConcurrent,
})
const initialSnapshot = ref(snapshot(form))
const dirty = computed(() => !saved.value && snapshot(form) !== initialSnapshot.value)
const locked = computed(() => !hydrated.value || submitting.value)

watch(form, () => {
  if (Object.keys(fieldErrors.value).length) fieldErrors.value = {}
}, { deep: true })

function selectKind(value: string) {
  if (!VALID_KINDS.has(value as TelephonyLineKind)) return
  if (props.line && (props.line.mode === 'a') !== (value === 'sip_trunk')) return
  form.kind = value as TelephonyLineKind
}

function selectAuthMethod(value: string) {
  if (VALID_AUTH_METHODS.has(value as TelephonyLineAuthMethod)) form.authMethod = value as TelephonyLineAuthMethod
}

function addNumberRow() {
  if (locked.value) return
  form.numbers.push({ key: nextRowKey++, number: '', followBusinessHours: false, destination: destinationDraft(null) })
}

function removeNumberRow(key: number) {
  if (locked.value) return
  const index = form.numbers.findIndex(row => row.key === key)
  if (index >= 0) form.numbers.splice(index, 1)
}

async function copyStaticAddress() {
  const address = hostInfo.value?.staticAddress
  if (!hydrated.value || !address) return
  try {
    await navigator.clipboard?.writeText(address)
    copiedIp.value = true
    if (copyTimer) clearTimeout(copyTimer)
    copyTimer = setTimeout(() => { copiedIp.value = false }, 2000)
  } catch {
    copiedIp.value = false
  }
}

/** The rows that say something: an untouched empty row is not sent. */
const filledNumbers = () => form.numbers.filter(row => row.number.trim() !== '' || row.destination.type !== 'none')

function buildPayload() {
  const numbers = filledNumbers().map((row): TelephonyLineNumberWrite => ({
    number: row.number.trim(),
    followBusinessHours: row.followBusinessHours && canFollow(row),
    destination: row.destination.type === 'none' ? null : destinationWrite({ ...row.destination, type: row.destination.type }),
  }))
  const base: Record<string, unknown> = {
    name: form.name.trim(),
    kind: form.kind,
    numbers,
    callerId: form.callerId.trim() || null,
    outboundFormat: form.outboundFormat.trim() || null,
    maxConcurrent: Number(form.maxConcurrent) || 1,
  }
  if (isSipTrunk.value) {
    base.authMethod = form.authMethod
    base.providerHost = form.providerHost.trim() || null
    base.providerPort = Number(form.providerPort) || 5060
    if (form.authMethod === 'credentials') {
      base.authUsername = form.authUsername.trim() || null
      if (form.authPassword.length > 0) base.authPassword = form.authPassword
    } else {
      base.authUsername = null
    }
  }
  return base
}

function stepForServerField(field: string | undefined): TelephonyLineStep | null {
  if (!field) return null
  if (BASICS_FIELDS.has(field)) return 'basics'
  if (CONNECTION_FIELDS.has(field)) return 'connection'
  if (field === 'numbers') return 'numbers'
  if (OUTBOUND_FIELDS.has(field)) return 'outbound'
  return null
}

function validateStep(target: TelephonyLineStep): boolean {
  if (target === 'basics') {
    if (!form.name.trim()) {
      fieldErrors.value = { name: t('telephony.settings.lineNameRequired') }
      return false
    }
    return true
  }
  if (target === 'connection') return true
  if (target === 'numbers') {
    if (filledNumbers().some(row => destinationIncomplete(row.destination))) {
      fieldErrors.value = { numbers: t('telephony.destination.incomplete') }
      return false
    }
    return true
  }
  if (!validateStep('basics')) {
    emit('error-step', 'basics')
    return false
  }
  if (!validateStep('numbers')) {
    emit('error-step', 'numbers')
    return false
  }
  return true
}

async function submit() {
  if (locked.value) return
  summaryError.value = null
  fieldErrors.value = {}
  if (isStepped.value) {
    if (!validateStep('outbound')) return
  } else {
    if (!form.name.trim()) {
      fieldErrors.value = { name: t('telephony.settings.lineNameRequired') }
      return
    }
    if (filledNumbers().some(row => destinationIncomplete(row.destination))) {
      fieldErrors.value = { numbers: t('telephony.destination.incomplete') }
      return
    }
  }

  submitting.value = true
  try {
    const endpoint = props.line ? `/api/v1/telephony/lines/${props.line.id}` : '/api/v1/telephony/lines'
    const written = await $api(endpoint, {
      method: props.line ? 'PATCH' : 'POST',
      body: buildPayload(),
      schema: TelephonyLineWriteSchema,
    })
    const cached = queryClient.getQueryData<TelephonyLineList>(TELEPHONY_LINES_KEY)
    queryClient.setQueryData(TELEPHONY_LINES_KEY, upsertLineInList(cached, stripLineProvisioning(written)))
    if (written.provisioning && me.value) {
      setProvisioning({
        userId: me.value.id,
        companyId: me.value.company.id,
        lineId: written.id,
        lineName: written.name,
        provisioning: written.provisioning,
      })
    }
    form.authPassword = ''
    initialSnapshot.value = snapshot(form)
    if (!isEdit.value) saved.value = true
    emit('saved', written)
  } catch (error) {
    if (error instanceof ApiError) {
      summaryError.value = error.message
      if (error.field && FORM_FIELDS.has(error.field)) {
        fieldErrors.value = { [error.field]: error.message }
      }
      if (isStepped.value) {
        const targetStep = stepForServerField(error.field)
        if (targetStep) emit('error-step', targetStep)
      }
    } else {
      summaryError.value = t('errors.generic')
    }
  } finally {
    submitting.value = false
  }
}

function onFormSubmit() {
  if (locked.value) return
  if (isStepped.value && props.activeStep !== 'outbound') {
    emit('next')
    return
  }
  return submit()
}

defineExpose({ validateStep, submit, isPending: submitting })
</script>

<template>
  <form class="grid gap-(--liwan-gap-card)" novalidate data-testid="telephony-line-form" @submit.prevent="onFormSubmit">
    <SharedUnsavedChanges :dirty="dirty" />

    <UAlert
      v-if="summaryError"
      role="alert"
      color="error"
      variant="subtle"
      icon="i-lucide-circle-alert"
      :description="summaryError"
      data-testid="telephony-line-form-error"
    />

    <div v-show="!isStepped || props.activeStep === 'basics'" class="grid gap-(--liwan-gap-card)" data-testid="telephony-line-step-basics">
      <SharedFormSection panel :title="t('telephony.settings.lineBasicsTitle')">
      <div class="grid gap-(--liwan-gap-card)">
        <UFormField
          name="line-name"
          :label="t('telephony.settings.lineName')"
          :help="t('telephony.settings.lineNameHint')"
          required
          :error="fieldErrors.name"
        >
          <UInput
            v-model="form.name"
            class="w-full"
            maxlength="120"
            :placeholder="t('telephony.settings.lineNamePlaceholder')"
            :disabled="locked"
            data-testid="telephony-line-name"
          />
        </UFormField>

        <UFormField
          name="line-kind"
          :label="t('telephony.settings.lineKind')"
          :help="isEdit ? t('telephony.settings.lineKindEditHint') : undefined"
          :error="fieldErrors.kind"
        >
          <SharedOptionCards
            :model-value="form.kind"
            :options="kindOptions"
            :label="t('telephony.settings.lineKind')"
            :disabled="locked"
            data-testid="telephony-line-kind"
            @update:model-value="selectKind"
          />
        </UFormField>
      </div>
      </SharedFormSection>
    </div>

    <div v-show="!isStepped || props.activeStep === 'connection'" class="grid gap-(--liwan-gap-card)" data-testid="telephony-line-step-connection">
      <SharedFormSection panel :title="t('telephony.settings.lineConnectionTitle')">
      <div v-if="isSipTrunk" class="grid gap-(--liwan-gap-card)">
        <UFormField name="line-auth-method" :label="t('telephony.settings.lineAuthMethod')" :error="fieldErrors.authMethod">
          <SharedOptionCards
            :model-value="form.authMethod"
            :options="authMethodOptions"
            :label="t('telephony.settings.lineAuthMethod')"
            :disabled="locked"
            data-testid="telephony-line-auth-method"
            @update:model-value="selectAuthMethod"
          />
        </UFormField>

        <UAlert
          v-if="form.authMethod === 'ip'"
          color="info"
          variant="subtle"
          icon="i-lucide-network"
          :title="t('telephony.settings.lineStaticIpTitle')"
          data-testid="telephony-line-static-ip-alert"
        >
          <template #description>
            <div v-if="hostInfo?.staticAddress" class="mt-1 flex flex-wrap items-center justify-between gap-2">
              <div class="grid gap-1">
                <p class="text-xs">{{ t('telephony.settings.lineStaticIpHint') }}</p>
                <bdi dir="ltr" class="font-mono text-sm font-semibold text-highlighted" data-testid="telephony-line-static-ip">
                  {{ hostInfo.staticAddress }}
                </bdi>
              </div>
              <UButton
                type="button"
                size="xs"
                color="neutral"
                variant="outline"
                :icon="copiedIp ? 'i-lucide-check' : 'i-lucide-copy'"
                :label="copiedIp ? t('telephony.settings.copied') : t('telephony.settings.copy')"
                :disabled="!hydrated"
                data-testid="telephony-line-copy-ip"
                @click="copyStaticAddress"
              />
            </div>
            <p v-else class="mt-1 text-xs">
              {{ t('telephony.settings.lineStaticIpPending') }}
            </p>
          </template>
        </UAlert>

        <div class="liwan-auto-grid liwan-field-grid">
          <UFormField
            name="line-provider-host"
            :label="t('telephony.settings.lineProviderHost')"
            :help="t('telephony.settings.lineProviderHostHint')"
            :error="fieldErrors.providerHost"
          >
            <UInput
              v-model="form.providerHost"
              class="w-full"
              dir="ltr"
              maxlength="253"
              placeholder="sip.provider.example"
              :disabled="locked"
              data-testid="telephony-line-provider-host"
            />
          </UFormField>

          <UFormField
            name="line-provider-port"
            :label="t('telephony.settings.lineProviderPort')"
            :help="t('telephony.settings.lineProviderPortHint')"
            :error="fieldErrors.providerPort"
          >
            <UInputNumber
              v-model="form.providerPort"
              class="w-full"
              :min="1"
              :max="65535"
              :disabled="locked"
              data-testid="telephony-line-provider-port"
            />
          </UFormField>
        </div>

        <div v-if="form.authMethod === 'credentials'" class="liwan-auto-grid liwan-field-grid">
          <UFormField
            name="line-auth-username"
            :label="t('telephony.settings.lineAuthUsername')"
            :error="fieldErrors.authUsername"
          >
            <UInput
              v-model="form.authUsername"
              class="w-full"
              dir="ltr"
              maxlength="80"
              autocomplete="off"
              :disabled="locked"
              data-testid="telephony-line-auth-username"
            />
          </UFormField>

          <UFormField
            name="line-auth-password"
            :label="t('telephony.settings.lineAuthPassword')"
            :help="isEdit ? t('telephony.settings.lineAuthPasswordEditHint') : t('telephony.settings.lineAuthPasswordHint')"
            :error="fieldErrors.authPassword"
          >
            <UInput
              v-model="form.authPassword"
              type="password"
              class="w-full"
              dir="ltr"
              maxlength="128"
              autocomplete="new-password"
              :placeholder="isEdit ? t('telephony.settings.lineAuthPasswordKeepPlaceholder') : ''"
              :disabled="locked"
              data-testid="telephony-line-auth-password"
            />
          </UFormField>
        </div>
      </div>

      <div v-else class="grid gap-(--liwan-gap-card)">
        <UAlert
          color="info"
          variant="subtle"
          icon="i-lucide-router"
          :title="t('telephony.settings.lineGatewayInfoTitle')"
          data-testid="telephony-line-gateway-alert"
        >
          <template #description>
            <div class="mt-1 grid gap-1.5 text-xs">
              <p>{{ t('telephony.settings.lineGatewayInfoHint') }}</p>
              <p v-if="hostInfo?.sipHost && hostInfo?.sipPort">
                {{ t('telephony.settings.lineGatewaySipTarget') }}
                <bdi dir="ltr" class="ms-1 font-mono font-semibold text-highlighted tabular-nums">
                  {{ hostInfo.sipHost }}:{{ hostInfo.sipPort }}
                </bdi>
              </p>
              <p v-if="isEdit && line?.authUsername">
                {{ t('telephony.settings.provisioningUsername') }}:
                <bdi dir="ltr" class="ms-1 font-mono font-semibold text-highlighted">{{ line.authUsername }}</bdi>
              </p>
              <p>{{ t('telephony.settings.provisioningRenewHint') }}</p>
            </div>
          </template>
        </UAlert>
      </div>
      </SharedFormSection>
    </div>

    <div v-show="!isStepped || props.activeStep === 'numbers'" class="grid gap-(--liwan-gap-card)" data-testid="telephony-line-step-numbers">
      <SharedFormSection
        panel
        :title="t('telephony.settings.lineNumbersTitle')"
        :description="t('telephony.settings.lineNumbersHint')"
      >
      <div class="grid gap-(--liwan-gap-card)">
        <UAlert
          v-if="fieldErrors.numbers"
          role="alert"
          color="error"
          variant="subtle"
          :description="fieldErrors.numbers"
          data-testid="telephony-line-numbers-error"
        />

        <div v-if="form.numbers.length" class="grid gap-2" data-testid="telephony-line-number-rows">
          <SharedSubCard v-for="(row, index) in form.numbers" :key="row.key">
            <div class="flex flex-wrap items-end gap-2">
              <UFormField
                :name="`line-number-${index}`"
                :label="t('telephony.settings.lineNumber')"
                class="min-w-44 flex-1"
              >
                <UInput
                  v-model="row.number"
                  class="w-full"
                  dir="ltr"
                  placeholder="+966115000000"
                  :disabled="locked"
                  :data-testid="`telephony-line-number-input-${index}`"
                />
              </UFormField>

              <TelephonyDestinationField
                v-model="row.destination"
                class="flex-2"
                :name="`telephony-line-number-destination-${index}`"
                :label="t('telephony.settings.lineNumberDestination')"
                :types="destinationTypes(row)"
                :extensions="extensionOptions"
                :queues="queueOptions"
                :disabled="locked"
              />

              <SharedSettingRow v-if="canFollow(row)" :label="t('telephony.hours.follow')" :description="hoursEnabled ? t('telephony.hours.followHint') : t('telephony.hours.followWithdrawnHint')">
                <USwitch
                  v-model="row.followBusinessHours"
                  :aria-label="t('telephony.hours.follow')"
                  :disabled="locked"
                  :data-testid="`telephony-line-number-hours-${index}`"
                />
              </SharedSettingRow>

              <UButton
                type="button"
                color="neutral"
                variant="ghost"
                icon="i-lucide-trash-2"
                square
                :aria-label="t('telephony.settings.lineRemoveNumber')"
                :disabled="locked"
                :data-testid="`telephony-line-number-remove-${index}`"
                @click="removeNumberRow(row.key)"
              />
            </div>
          </SharedSubCard>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-2">
          <UButton
            type="button"
            size="sm"
            color="neutral"
            variant="outline"
            icon="i-lucide-plus"
            :disabled="locked"
            :label="t('telephony.settings.lineAddNumber')"
            data-testid="telephony-line-add-number"
            @click="addNumberRow"
          />
          <p v-if="!extensionsQuery.isLoading.value && !extensionRows.length" class="text-xs text-muted">
            {{ t('telephony.settings.lineNoExtensionsHint') }}
          </p>
        </div>
      </div>
      </SharedFormSection>
    </div>

    <div v-show="!isStepped || props.activeStep === 'outbound'" class="grid gap-(--liwan-gap-card)" data-testid="telephony-line-step-outbound">
      <SharedFormSection panel :title="t('telephony.settings.lineOutboundTitle')">
      <div class="liwan-auto-grid liwan-field-grid">
        <UFormField
          name="line-caller-id"
          :label="t('telephony.settings.lineCallerId')"
          :help="t('telephony.settings.lineCallerIdHint')"
          :error="fieldErrors.callerId"
        >
          <UInput
            v-model="form.callerId"
            class="w-full"
            dir="ltr"
            placeholder="+966115000000"
            :disabled="locked"
            data-testid="telephony-line-caller-id"
          />
        </UFormField>

        <UFormField
          name="line-outbound-format"
          :label="t('telephony.settings.lineOutboundFormat')"
          :help="t('telephony.settings.lineOutboundFormatHint')"
          :error="fieldErrors.outboundFormat"
        >
          <UInput
            v-model="form.outboundFormat"
            class="w-full"
            dir="ltr"
            inputmode="numeric"
            maxlength="10"
            placeholder="9665"
            :disabled="locked"
            data-testid="telephony-line-outbound-format"
          />
        </UFormField>

        <UFormField
          name="line-max-concurrent"
          :label="t('telephony.settings.lineMaxConcurrent')"
          :help="t('telephony.settings.lineMaxConcurrentHint')"
          :error="fieldErrors.maxConcurrent"
        >
          <UInputNumber
            v-model="form.maxConcurrent"
            class="w-full"
            :min="1"
            :max="1000"
            :disabled="locked"
            data-testid="telephony-line-max-concurrent"
          />
        </UFormField>
      </div>
      </SharedFormSection>
    </div>

    <SharedFormActions v-if="isStepped">
      <div class="flex flex-wrap items-center gap-2">
        <UButton
          v-if="props.activeStep === 'basics'"
          type="button"
          color="neutral"
          variant="outline"
          :to="backTo"
          :disabled="locked"
          :label="t('app.cancel')"
          data-testid="telephony-line-cancel"
        />
        <template v-else>
          <UButton
            type="button"
            color="neutral"
            variant="outline"
            icon="i-lucide-arrow-left"
            :ui="{ leadingIcon: 'rtl:rotate-180' }"
            :disabled="locked"
            :label="t('states.previous')"
            data-testid="telephony-line-prev"
            @click="emit('prev')"
          />
          <UButton
            type="button"
            color="neutral"
            variant="ghost"
            :to="backTo"
            :disabled="locked"
            :label="t('app.cancel')"
            data-testid="telephony-line-cancel"
          />
        </template>
      </div>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton
          v-if="props.activeStep !== 'outbound'"
          type="submit"
          color="primary"
          trailing-icon="i-lucide-arrow-right"
          :ui="{ trailingIcon: 'rtl:rotate-180' }"
          :disabled="locked"
          :label="t('states.next')"
          data-testid="telephony-line-next"
        />
        <UButton
          v-else
          type="submit"
          color="primary"
          icon="i-lucide-check"
          :disabled="!hydrated"
          :loading="submitting"
          :label="isEdit ? t('app.save') : t('telephony.settings.lineCreate')"
          data-testid="telephony-line-submit"
        />
      </div>
    </SharedFormActions>
    <SharedFormActions v-else>
      <div class="ms-auto flex flex-wrap gap-2">
        <UButton
          type="button"
          color="neutral"
          variant="outline"
          :to="backTo"
          :disabled="locked"
          :label="t('app.cancel')"
        />
        <UButton
          type="submit"
          :disabled="!hydrated"
          :loading="submitting"
          :label="isEdit ? t('app.save') : t('telephony.settings.lineCreate')"
          data-testid="telephony-line-submit"
        />
      </div>
    </SharedFormActions>
  </form>
</template>
