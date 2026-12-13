<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { TelephonyBusinessHours, TelephonyDestinationWrite, TelephonyIvrConfig, TelephonyIvrDestination, TelephonyIvrFallback, TelephonyIvrMenu, TelephonyLine, TelephonyPrompt } from '@liwan/contracts'
import { focusIvrGraph, ivrGraph, simulateIvr } from '../../composables/telephony/ivrRouting'
import { destinationDraft, type DestinationDraft, type DestinationItem } from '../../composables/telephony/destinationDraft'
import TelephonyIvrDiagram from './TelephonyIvrDiagram.vue'
import TelephonyDestinationField from './TelephonyDestinationField.vue'

const props = defineProps<{ modelValue: TelephonyIvrConfig; active: TelephonyIvrConfig; lines: TelephonyLine[]; hours?: TelephonyBusinessHours; prompts: TelephonyPrompt[]; extensions: DestinationItem[]; queues: DestinationItem[]; disabled: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: TelephonyIvrConfig]; preview: [id: number] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const locked = computed(() => props.disabled || !hydrated.value)
const fullGraph = computed(() => ivrGraph(props.modelValue, props.lines, props.hours))
const graphTarget = ref('')
const isolate = (value: string) => `\u2066${value}\u2069`
const graphItems = computed(() => [
  ...fullGraph.value.nodes.filter(node => node.kind === 'did' || node.kind === 'menu').map(node => ({ value: node.id, label: node.kind === 'did' ? isolate(node.label) : node.label })),
  { value: ':all', label: t('telephony.ivr.allPaths') },
])
watch(graphItems, items => { if (!items.some(item => item.value === graphTarget.value)) graphTarget.value = items[0]?.value ?? ':all' }, { immediate: true })
const graph = computed(() => focusIvrGraph(fullGraph.value, graphTarget.value))
const selected = ref('')
watch(graph, value => { if (!value.nodes.some(node => node.id === selected.value)) selected.value = value.nodes[0]?.id ?? '' }, { immediate: true })
const node = computed(() => fullGraph.value.nodes.find(item => item.id === selected.value))
const menu = computed(() => props.modelValue.menus.find(item => item.key === node.value?.menuKey))
const did = computed(() => props.lines.find(line => line.id === node.value?.lineId)?.numbers.find(item => item.number === node.value?.number))
const binding = computed(() => props.modelValue.bindings.find(item => item.lineId === node.value?.lineId && item.number === node.value?.number)?.menuKey ?? ':direct')
const promptItems = computed(() => props.prompts.map(prompt => ({ value: prompt.id, label: prompt.name })))
const menuItems = computed(() => [{ value: ':direct', label: t('telephony.ivr.direct') }, ...props.modelValue.menus.map(menu => ({ value: menu.key, label: menu.name }))])
const protectedMenu = computed(() => Boolean(menu.value && [props.modelValue, props.active].some(config => config.bindings.some(binding => binding.menuKey === menu.value!.key))))
const menuReferences = computed(() => menu.value ? [...new Set([props.modelValue, props.active].flatMap(config => config.bindings.filter(binding => binding.menuKey === menu.value!.key).map(binding => binding.number)))] : [])
const copy = (): TelephonyIvrConfig => JSON.parse(JSON.stringify(props.modelValue))
function patchMenu(patch: Partial<TelephonyIvrMenu>) {
  if (locked.value || !menu.value) return
  const value = copy(); Object.assign(value.menus.find(item => item.key === menu.value!.key)!, patch); emit('update:modelValue', value)
}
function initialDestination(): TelephonyIvrDestination {
  return props.extensions[0] ? { type: 'extension', extensionId: Number(props.extensions[0].value) } : props.queues[0] ? { type: 'queue', queueId: Number(props.queues[0].value) } : { type: 'extension', extensionId: 0 }
}
function addMenu() {
  if (locked.value || props.modelValue.menus.length >= 32) return
  const value = copy()
  const key = `menu_${crypto.randomUUID().replaceAll('-', '')}`
  value.menus.push({ key, name: t('telephony.ivr.newMenu'), promptId: props.prompts[0]?.id ?? 0, timeoutSeconds: 5, attempts: 2, options: [{ digit: '1', destination: initialDestination() }], fallback: { type: 'hangup' } })
  graphTarget.value = `menu:${key}`; selected.value = `menu:${key}`; emit('update:modelValue', value)
}
function removeMenu() {
  if (locked.value || protectedMenu.value || !menu.value) return
  const value = copy(); value.menus = value.menus.filter(item => item.key !== menu.value!.key); emit('update:modelValue', value)
}
function bind(menuKey: string) {
  if (locked.value || !node.value?.lineId || !node.value.number) return
  const value = copy()
  value.bindings = value.bindings.filter(item => item.lineId !== node.value!.lineId || item.number !== node.value!.number)
  if (menuKey !== ':direct') value.bindings.push({ lineId: node.value.lineId, number: node.value.number, menuKey })
  emit('update:modelValue', value)
}
function setClosedPrompt(id: number) { if (!locked.value) emit('update:modelValue', { ...copy(), closedPromptId: id || null }) }
function editOption(index: number, patch: Partial<TelephonyIvrMenu['options'][number]>) {
  if (!menu.value) return
  patchMenu({ options: menu.value.options.map((option, position) => position === index ? { ...option, ...patch } : option) })
}
function addOption() {
  if (!menu.value || menu.value.options.length >= 10) return
  const digit = Array.from({ length: 10 }, (_, index) => String(index)).find(digit => !menu.value!.options.some(option => option.digit === digit))!
  patchMenu({ options: [...menu.value.options, { digit, destination: initialDestination() }] })
}
function asDraft(destination: TelephonyIvrFallback): DestinationDraft {
  return { ...destinationDraft(null), type: destination.type, extensionId: destination.type === 'extension' ? String(destination.extensionId || '') : '', queueId: destination.type === 'queue' ? String(destination.queueId || '') : '' }
}
function asDestination(value: DestinationDraft): TelephonyIvrFallback {
  return value.type === 'queue' ? { type: 'queue', queueId: Number(value.queueId) } : value.type === 'extension' ? { type: 'extension', extensionId: Number(value.extensionId) } : { type: 'hangup' }
}
function optionDestination(index: number, value: DestinationDraft) {
  const destination = asDestination(value)
  if (destination.type !== 'hangup') editOption(index, { destination })
}
function destinationLabel(destination: TelephonyDestinationWrite | null | undefined): string {
  if (destination?.type === 'extension') return props.extensions.find(item => item.value === String(destination.extensionId))?.label ?? t('telephony.ivr.unassigned')
  if (destination?.type === 'queue') return props.queues.find(item => item.value === String(destination.queueId))?.label ?? t('telephony.ivr.unassigned')
  if (destination?.type === 'hangup') return t('telephony.destination.type.hangup')
  if (destination?.type === 'announcement') return t(`telephony.destination.announcement.${destination.announcement}`)
  return t('telephony.ivr.unassigned')
}
const destinationLabels = computed(() => Object.fromEntries(graph.value.nodes.map(node => [node.id, destinationLabel(node.destination)])))
const simulator = ref({ did: '', date: '', time: '', digits: '', missingAudio: false })
const didItems = computed(() => props.lines.flatMap(line => line.numbers.map(did => ({ value: `${line.id}:${did.number}`, label: `${isolate(did.number)} · ${line.name}` }))))
watch(didItems, items => { if (!items.some(item => item.value === simulator.value.did)) simulator.value.did = items[0]?.value ?? '' }, { immediate: true })
const simulation = computed(() => {
  const [id, number] = simulator.value.did.split(':')
  const line = props.lines.find(line => line.id === Number(id))
  return line && number && simulator.value.date && simulator.value.time ? simulateIvr(props.modelValue, line, props.hours, number, simulator.value.date, simulator.value.time, simulator.value.digits ? simulator.value.digits.split(',').map(value => value.trim()) : [], !simulator.value.missingAudio) : null
})
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <SharedRecordSection variant="panel" :title="t('telephony.ivr.diagram')" :description="t('telephony.ivr.scope')">
      <template #actions><UButton type="button" icon="i-lucide-plus" :label="t('telephony.ivr.addMenu')" :disabled="locked || modelValue.menus.length >= 32" data-testid="ivr-add-menu" @click="addMenu" /></template>
      <UFormField v-if="fullGraph.nodes.length" class="mb-4" name="ivr-graph-scope" :label="t('telephony.ivr.graphScope')"><USelect v-model="graphTarget" :items="graphItems" class="w-full" :disabled="!hydrated" /></UFormField>
      <SharedEmptyState v-if="!graph.nodes.length" icon="i-lucide-workflow" :title="t('telephony.ivr.empty')" :description="t('telephony.ivr.emptyHint')" />
      <div v-else class="grid min-w-0 items-start gap-(--liwan-gap-card) xl:grid-cols-3">
        <div class="min-w-0 xl:col-span-2"><TelephonyIvrDiagram :graph="graph" :selected="selected" :highlight="simulation?.path ?? []" :destination-labels="destinationLabels" @select="selected = $event" /></div>
        <SharedSubCard class="min-w-0" aria-live="polite">
          <div class="grid gap-(--liwan-gap-card)">
            <h2 class="text-sm font-semibold"><bdi v-if="node?.kind === 'did'" dir="ltr">{{ node.label }}</bdi><template v-else>{{ menu?.name || t(`telephony.ivr.node.${node?.kind ?? 'did'}`) }}</template></h2>
            <template v-if="node?.kind === 'did' || node?.kind === 'direct'">
              <UFormField name="ivr-binding" :label="t('telephony.ivr.menuForNumber')"><USelect :model-value="binding" :items="menuItems" class="w-full" :disabled="locked" data-testid="ivr-binding" @update:model-value="bind(String($event))" /></UFormField>
              <p class="text-xs text-muted">{{ t('telephony.ivr.directHint') }}</p>
              <p class="text-sm">{{ t(did?.followBusinessHours ? 'telephony.ivr.followsHours' : 'telephony.ivr.alwaysOpen') }}</p>
              <UButton :to="`/settings/apps/telephony/lines/${node.lineId}/edit`" color="neutral" variant="link" :label="t('telephony.ivr.editNumber')" />
            </template>
            <template v-else-if="node?.kind === 'hours' || node?.kind === 'closed'">
              <p class="text-sm text-muted">{{ t('telephony.ivr.hoursHint', { timezone: hours?.timezone ? isolate(hours.timezone) : '' }) }}</p>
              <UFormField v-if="node.kind === 'closed'" name="closed-prompt" :label="t('telephony.ivr.closedPrompt')"><USelect :model-value="modelValue.closedPromptId ?? 0" :items="[{ value: 0, label: t('telephony.ivr.noPrompt') }, ...promptItems]" class="w-full" :disabled="locked" @update:model-value="setClosedPrompt(Number($event))" /></UFormField>
              <p v-if="node.kind === 'closed'" class="text-sm">{{ destinationLabel(node.destination) }}</p>
              <UButton v-if="node.kind === 'closed' && modelValue.closedPromptId" type="button" color="neutral" variant="outline" icon="i-lucide-play" :label="t('telephony.ivr.prompts.listen')" :disabled="locked" @click="emit('preview', modelValue.closedPromptId!)" />
              <UButton to="/settings/apps/telephony#businessHours" color="neutral" variant="link" :label="t('telephony.ivr.editHours')" />
            </template>
            <template v-else-if="menu">
              <UFormField name="ivr-menu-name" :label="t('telephony.ivr.menuName')"><UInput :model-value="menu.name" :maxlength="80" class="w-full" :disabled="locked" @update:model-value="patchMenu({ name: String($event) })" /></UFormField>
              <UFormField name="ivr-prompt" :label="t('telephony.ivr.welcomePrompt')"><USelect :model-value="menu.promptId || undefined" :items="promptItems" :placeholder="t('telephony.ivr.choosePrompt')" class="w-full" :disabled="locked" @update:model-value="patchMenu({ promptId: Number($event) })" /></UFormField>
              <UButton v-if="menu.promptId" type="button" color="neutral" variant="outline" icon="i-lucide-play" :label="t('telephony.ivr.prompts.listen')" :disabled="locked" @click="emit('preview', menu.promptId)" />
              <div class="grid grid-cols-2 gap-2">
                <UFormField name="ivr-timeout" :label="t('telephony.ivr.timeout')"><UInput :model-value="menu.timeoutSeconds" type="number" dir="ltr" :min="2" :max="30" class="w-full" :disabled="locked" @update:model-value="patchMenu({ timeoutSeconds: Number($event) })" /></UFormField>
                <UFormField name="ivr-attempts" :label="t('telephony.ivr.attempts')"><UInput :model-value="menu.attempts" type="number" dir="ltr" :min="1" :max="3" class="w-full" :disabled="locked" @update:model-value="patchMenu({ attempts: Number($event) })" /></UFormField>
              </div>
              <div v-for="(option, index) in menu.options" :key="index" class="grid gap-2">
                <UFormField :name="`ivr-digit-${index}`" :label="t('telephony.ivr.digit')"><USelect :model-value="option.digit" :items="Array.from({ length: 10 }, (_, digit) => String(digit))" class="w-full" :disabled="locked" :data-testid="`ivr-option-digit-${index}`" @update:model-value="editOption(index, { digit: String($event) })" /></UFormField>
                <TelephonyDestinationField :model-value="asDraft(option.destination)" :types="queues.length ? ['extension', 'queue'] : ['extension']" :extensions="extensions" :queues="queues" :label="t('telephony.ivr.destination')" :name="`ivr-option-${index}`" :disabled="locked" @update:model-value="optionDestination(index, $event)" />
                <UButton type="button" color="error" variant="ghost" :label="t('telephony.ivr.removeOption')" :disabled="locked || menu.options.length <= 1" @click="patchMenu({ options: menu.options.filter((_, position) => position !== index) })" />
              </div>
              <UButton type="button" color="neutral" variant="outline" icon="i-lucide-plus" :label="t('telephony.ivr.addOption')" :disabled="locked || menu.options.length >= 10" data-testid="ivr-add-option" @click="addOption" />
              <TelephonyDestinationField :model-value="asDraft(menu.fallback)" :types="queues.length ? ['extension', 'queue', 'hangup'] : ['extension', 'hangup']" :extensions="extensions" :queues="queues" :label="t('telephony.ivr.fallback')" name="ivr-fallback" :disabled="locked" @update:model-value="patchMenu({ fallback: asDestination($event) })" />
              <p class="text-xs text-muted">{{ t('telephony.ivr.fallbackHint') }}</p>
              <template v-if="protectedMenu"><p class="text-xs text-muted">{{ t('telephony.ivr.menuInUse') }}</p><ul class="list-inside list-disc text-xs text-muted"><li v-for="number in menuReferences" :key="number" dir="ltr">{{ number }}</li></ul></template>
              <UButton type="button" color="error" variant="outline" :label="t('telephony.ivr.removeMenu')" :disabled="locked || protectedMenu" data-testid="ivr-remove-menu" @click="removeMenu" />
            </template>
          </div>
        </SharedSubCard>
      </div>
      <div v-if="modelValue.menus.length" class="mt-4 flex flex-wrap gap-2" :aria-label="t('telephony.ivr.menus')"><UButton v-for="menu in modelValue.menus" :key="menu.key" type="button" color="neutral" variant="outline" :label="menu.name" :disabled="locked" @click="graphTarget = `menu:${menu.key}`; selected = `menu:${menu.key}`" /></div>
    </SharedRecordSection>
    <SharedRecordSection variant="panel" :title="t('telephony.ivr.simulator')" :description="t('telephony.ivr.simulatorHint', { timezone: hours?.timezone ?? '' })">
      <div class="liwan-auto-grid liwan-field-grid">
        <UFormField name="simulate-number" :label="t('telephony.ivr.number')"><USelect v-model="simulator.did" :items="didItems" class="w-full" :disabled="!hydrated" /></UFormField>
        <UFormField name="simulate-date" :label="t('telephony.ivr.date')"><UInput v-model="simulator.date" type="date" class="w-full" :disabled="!hydrated" /></UFormField>
        <UFormField name="simulate-time" :label="t('telephony.ivr.time')"><UInput v-model="simulator.time" type="time" class="w-full" :disabled="!hydrated" /></UFormField>
        <UFormField name="simulate-digits" :label="t('telephony.ivr.simulatorDigits')" :description="t('telephony.ivr.digitsHelp')"><UInput v-model="simulator.digits" dir="ltr" class="w-full" :placeholder="t('telephony.ivr.digitsHint')" :disabled="!hydrated" /></UFormField>
      </div>
      <UFormField class="mt-4" name="simulate-missing-audio" :label="t('telephony.ivr.missingAudio')"><USwitch v-model="simulator.missingAudio" :disabled="!hydrated" :aria-label="t('telephony.ivr.missingAudio')" /></UFormField>
      <UAlert v-if="simulation" class="mt-4" color="neutral" variant="subtle" role="status" :title="t(`telephony.ivr.reason.${simulation.reason}`)" :description="destinationLabel(simulation.destination)" />
    </SharedRecordSection>
  </div>
</template>
