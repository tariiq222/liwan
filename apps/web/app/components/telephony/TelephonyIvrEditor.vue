<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { TelephonyIvrConfigSchema } from '@liwan/contracts'
import type { TelephonyBusinessHours, TelephonyDestinationWrite, TelephonyIvrConfig, TelephonyIvrDestination, TelephonyIvrFallback, TelephonyIvrMenu, TelephonyLine, TelephonyPrompt } from '@liwan/contracts'
import { focusIvrGraph, ivrGraph, ivrMenuReferences, ivrStructureError, simulateIvr } from '../../composables/telephony/ivrRouting'
import { destinationDraft, type DestinationDraft, type DestinationItem } from '../../composables/telephony/destinationDraft'
import TelephonyIvrDiagram from './TelephonyIvrDiagram.vue'
import TelephonyDestinationField from './TelephonyDestinationField.vue'

const props = defineProps<{ modelValue: TelephonyIvrConfig; active: TelephonyIvrConfig; lines: TelephonyLine[]; hours?: TelephonyBusinessHours; prompts: TelephonyPrompt[]; extensions: DestinationItem[]; queues: DestinationItem[]; disabled: boolean; readonly?: boolean; view?: 'routing' | 'simulator' }>()
const emit = defineEmits<{ 'update:modelValue': [value: TelephonyIvrConfig]; preview: [id: number]; routing: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const locked = computed(() => props.disabled || !hydrated.value)
const fullGraph = computed(() => ivrGraph(props.modelValue, props.lines, props.hours))
const graphTarget = ref('')
const isolate = (value: string) => `\u2066${value}\u2069`
const graphItems = computed(() => [
  ...['menu', 'did'].flatMap(kind => fullGraph.value.nodes.filter(node => node.kind === kind)).map(node => ({ value: node.id, label: node.kind === 'did' ? isolate(node.label) : node.label })),
  { value: ':all', label: t('telephony.ivr.allPaths') },
])
watch(graphItems, items => { if (!items.some(item => item.value === graphTarget.value)) graphTarget.value = items[0]?.value ?? ':all' }, { immediate: true })
const graph = computed(() => focusIvrGraph(fullGraph.value, graphTarget.value, true))
const menuTrail = ref<string[]>([])
const selected = ref('')
watch(graph, value => { if (!value.nodes.some(node => node.id === selected.value)) selected.value = value.nodes[0]?.id ?? '' }, { immediate: true })
const node = computed(() => fullGraph.value.nodes.find(item => item.id === selected.value))
const menu = computed(() => props.modelValue.menus.find(item => item.key === node.value?.menuKey))
const did = computed(() => props.lines.find(line => line.id === node.value?.lineId)?.numbers.find(item => item.number === node.value?.number))
const binding = computed(() => props.modelValue.bindings.find(item => item.lineId === node.value?.lineId && item.number === node.value?.number)?.menuKey ?? ':direct')
const promptItems = computed(() => props.prompts.map(prompt => ({ value: prompt.id, label: prompt.name })))
const menuItems = computed(() => [{ value: ':direct', label: t('telephony.ivr.direct') }, ...props.modelValue.menus.map(menu => ({ value: menu.key, label: menu.name }))])
const submenuReferences = computed(() => menu.value ? ivrMenuReferences(menu.value.key, [props.modelValue, props.active]) : [])
const protectedMenu = computed(() => Boolean(menu.value && (submenuReferences.value.length || [props.modelValue, props.active].some(config => config.bindings.some(binding => binding.menuKey === menu.value!.key)))))
const structureError = computed(() => ivrStructureError(props.modelValue))
const validConfiguration = computed(() => TelephonyIvrConfigSchema.safeParse(props.modelValue).success)
const editError = ref('')
const menuReferences = computed(() => menu.value ? [...new Set([props.modelValue, props.active].flatMap(config => config.bindings.filter(binding => binding.menuKey === menu.value!.key).map(binding => binding.number)))] : [])
const copy = (): TelephonyIvrConfig => JSON.parse(JSON.stringify(props.modelValue))
function patchMenu(patch: Partial<TelephonyIvrMenu>) {
  if (locked.value || !menu.value) return
  const value = copy(); Object.assign(value.menus.find(item => item.key === menu.value!.key)!, patch)
  const error = ivrStructureError(value)
  if (error) { editError.value = t(`telephony.ivr.graphError.${error}`); return }
  editError.value = ''; emit('update:modelValue', value)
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
const optionTypes = computed(() => [
  { value: 'extension', label: t('telephony.destination.type.extension') },
  ...(props.queues.length ? [{ value: 'queue', label: t('telephony.destination.type.queue') }] : []),
  { value: 'menu', label: t('telephony.ivr.submenu') },
])
function submenuItems(index: number) {
  return props.modelValue.menus.map(target => {
    const value = copy()
    const source = value.menus.find(item => item.key === menu.value?.key)
    if (source?.options[index]) source.options[index]!.destination = { type: 'menu', menuKey: target.key }
    const error = ivrStructureError(value)
    return { value: target.key, label: target.name, disabled: Boolean(error) }
  })
}
function setOptionType(index: number, type: string) {
  if (type === 'menu') {
    const target = submenuItems(index).find(item => !item.disabled)
    if (target) editOption(index, { destination: { type: 'menu', menuKey: target.value } })
    else editError.value = t('telephony.ivr.noSubmenu')
  } else editOption(index, { destination: type === 'queue' ? { type: 'queue', queueId: Number(props.queues[0]?.value ?? 0) } : { type: 'extension', extensionId: Number(props.extensions[0]?.value ?? 0) } })
}
function chooseTarget(value: string) { editError.value = ''; menuTrail.value = []; graphTarget.value = value; selected.value = value }
function openMenu(key: string) {
  editError.value = ''
  const target = `menu:${key}`
  if (graphTarget.value !== target && graphTarget.value !== ':all') menuTrail.value.push(graphTarget.value)
  graphTarget.value = target; selected.value = target
}
function backMenu() {
  editError.value = ''
  const target = menuTrail.value.pop()
  if (target) { graphTarget.value = target; selected.value = target }
}
function jumpTrail(index: number) {
  editError.value = ''
  const target = menuTrail.value[index]
  if (target) { menuTrail.value = menuTrail.value.slice(0, index); graphTarget.value = target; selected.value = target }
}
const routeName = (id: string) => fullGraph.value.nodes.find(item => item.id === id)?.label ?? t('telephony.ivr.allPaths')
function selectNode(id: string) {
  const target = fullGraph.value.nodes.find(item => item.id === id)
  if (target?.kind === 'did') { graphTarget.value = id; selected.value = id }
  else if (target?.kind === 'menu') openMenu(target.menuKey!)
  else if (target?.destination?.type === 'menu') openMenu(target.destination.menuKey)
  else selected.value = id
}
function destinationLabel(destination: TelephonyDestinationWrite | TelephonyIvrDestination | null | undefined): string {
  if (destination?.type === 'menu') return props.modelValue.menus.find(menu => menu.key === destination.menuKey)?.name ?? t('telephony.ivr.unassigned')
  if (destination?.type === 'extension') return props.extensions.find(item => item.value === String(destination.extensionId))?.label ?? t('telephony.ivr.unassigned')
  if (destination?.type === 'queue') return props.queues.find(item => item.value === String(destination.queueId))?.label ?? t('telephony.ivr.unassigned')
  if (destination?.type === 'hangup') return t('telephony.destination.type.hangup')
  if (destination?.type === 'announcement') return t(`telephony.destination.announcement.${destination.announcement}`)
  return t('telephony.ivr.unassigned')
}
const destinationLabels = computed(() => Object.fromEntries(fullGraph.value.nodes.map(node => [node.id, destinationLabel(node.destination)])))
function simulationStepLabel(id: string): string {
  const step = fullGraph.value.nodes.find(item => item.id === id)
  if (!step) return ''
  if (step.kind === 'did') return `${t('telephony.ivr.number')} · ${isolate(step.label)}`
  if (step.kind === 'hours') return `${t('telephony.ivr.node.hours')} · ${isolate(step.label)}`
  if (step.kind === 'menu') return step.label
  if (step.kind === 'option') return t('telephony.ivr.press', { digit: step.digit })
  return `${t(`telephony.ivr.node.${step.kind}`)} · ${destinationLabel(step.destination)}`
}
function selectSimulationStep(id: string) {
  const step = fullGraph.value.nodes.find(item => item.id === id)
  if (!step) return
  graphTarget.value = step.menuKey ? `menu:${step.menuKey}` : `did:${step.lineId}:${step.number}`
  selected.value = id
  emit('routing')
}
const simulator = ref({ did: '', date: '', time: '', digits: '', missingAudio: false, mediaMenu: ':entry' })
const didItems = computed(() => props.lines.flatMap(line => line.numbers.map(did => ({ value: `${line.id}:${did.number}`, label: `${isolate(did.number)} · ${line.name}` }))))
watch(didItems, items => { if (!items.some(item => item.value === simulator.value.did)) simulator.value.did = items[0]?.value ?? '' }, { immediate: true })
const simulation = computed(() => {
  const [id, number] = simulator.value.did.split(':')
  const line = props.lines.find(line => line.id === Number(id))
  return line && number && simulator.value.date && simulator.value.time ? simulateIvr(props.modelValue, line, props.hours, number, simulator.value.date, simulator.value.time, simulator.value.digits ? simulator.value.digits.split(',').map(value => value.trim()) : [], simulator.value.missingAudio ? (simulator.value.mediaMenu === ':entry' ? false : [simulator.value.mediaMenu]) : true) : null
})
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <SharedRecordSection v-if="view !== 'simulator'" variant="panel">
      <div class="mb-4 flex min-w-0 flex-wrap items-end justify-between gap-2">
        <UFormField v-if="fullGraph.nodes.length" class="w-64 max-w-full" name="ivr-graph-scope" :label="t('telephony.ivr.graphScope')"><USelect :model-value="graphTarget" :items="graphItems" class="w-full" :disabled="!hydrated" data-testid="ivr-route-picker" @update:model-value="chooseTarget(String($event))" /></UFormField>
        <UButton v-if="!readonly" type="button" color="neutral" variant="outline" icon="i-lucide-plus" :label="t('telephony.ivr.addMenu')" :disabled="locked || modelValue.menus.length >= 32" data-testid="ivr-add-menu" @click="addMenu" />
      </div>
      <nav v-if="menuTrail.length" class="mb-4 flex flex-wrap items-center gap-2" :aria-label="t('telephony.ivr.menuTrail')">
        <UButton type="button" color="neutral" variant="ghost" icon="i-lucide-arrow-right" class="ltr:[&_svg]:rotate-180" :label="t('telephony.ivr.previousMenu')" :disabled="!hydrated" data-testid="ivr-menu-back" @click="backMenu" />
        <template v-for="(id, index) in menuTrail" :key="`${id}-${index}`"><UButton type="button" color="neutral" variant="link" size="sm" :label="routeName(id)" :disabled="!hydrated" @click="jumpTrail(index)" /><UIcon name="i-lucide-chevron-left" class="size-3 text-dimmed ltr:rotate-180" /></template>
        <span class="text-sm font-semibold">{{ routeName(graphTarget) }}</span>
      </nav>
      <UAlert v-if="structureError || editError || !validConfiguration" class="mb-4" color="error" variant="subtle" role="alert" :description="editError || (structureError ? t(`telephony.ivr.graphError.${structureError}`) : t('telephony.ivr.invalid'))" data-testid="ivr-graph-error" />
      <SharedEmptyState v-if="!graph.nodes.length" icon="i-lucide-workflow" :title="t('telephony.ivr.empty')" :description="t('telephony.ivr.emptyHint')" />
      <div v-if="graph.nodes.length" class="grid min-w-0 items-start gap-(--liwan-gap-card) lg:grid-cols-3">
        <div class="min-w-0 lg:col-span-2"><TelephonyIvrDiagram :graph="graph" :selected="selected" :highlight="simulation?.path ?? []" :destination-labels="destinationLabels" @select="selectNode" /></div>
        <SharedSubCard class="min-w-0" aria-live="polite">
          <div class="grid gap-(--liwan-gap-card) lg:max-h-144 lg:overflow-auto lg:pe-1">
            <h2 class="text-sm font-semibold"><bdi v-if="node?.kind === 'did'" dir="ltr">{{ node.label }}</bdi><template v-else>{{ menu?.name || t(`telephony.ivr.node.${node?.kind ?? 'did'}`) }}</template></h2>
            <template v-if="node?.kind === 'did' || node?.kind === 'direct'">
              <UFormField name="ivr-binding" :label="t('telephony.ivr.menuForNumber')"><USelect :model-value="binding" :items="menuItems" class="w-full" :disabled="locked" data-testid="ivr-binding" @update:model-value="bind(String($event))" /></UFormField>
              <p class="text-xs text-muted">{{ t('telephony.ivr.directHint') }}</p>
              <p class="text-sm">{{ t(did?.followBusinessHours ? 'telephony.ivr.followsHours' : 'telephony.ivr.alwaysOpen') }}</p>
              <UButton v-if="!readonly" :to="`/settings/apps/telephony/lines/${node.lineId}/edit`" color="neutral" variant="link" :label="t('telephony.ivr.editNumber')" />
            </template>
            <template v-else-if="node?.kind === 'hours' || node?.kind === 'closed'">
              <p class="text-sm text-muted">{{ t('telephony.ivr.hoursHint', { timezone: hours?.timezone ? isolate(hours.timezone) : '' }) }}</p>
              <UFormField v-if="node.kind === 'closed'" name="closed-prompt" :label="t('telephony.ivr.closedPrompt')"><USelect :model-value="modelValue.closedPromptId ?? 0" :items="[{ value: 0, label: t('telephony.ivr.noPrompt') }, ...promptItems]" class="w-full" :disabled="locked" @update:model-value="setClosedPrompt(Number($event))" /></UFormField>
              <p v-if="node.kind === 'closed'" class="text-sm">{{ destinationLabel(node.destination) }}</p>
              <UButton v-if="node.kind === 'closed' && modelValue.closedPromptId" type="button" color="neutral" variant="outline" icon="i-lucide-play" :label="t('telephony.ivr.prompts.listen')" :disabled="!hydrated" @click="emit('preview', modelValue.closedPromptId!)" />
              <UButton v-if="!readonly" to="/settings/apps/telephony#businessHours" color="neutral" variant="link" :label="t('telephony.ivr.editHours')" />
            </template>
            <template v-else-if="menu">
              <UFormField name="ivr-menu-name" :label="t('telephony.ivr.menuName')"><UInput :model-value="menu.name" :maxlength="80" class="w-full" :disabled="locked" @update:model-value="patchMenu({ name: String($event) })" /></UFormField>
              <UFormField name="ivr-prompt" :label="t('telephony.ivr.welcomePrompt')"><USelect :model-value="menu.promptId || undefined" :items="promptItems" :placeholder="t('telephony.ivr.choosePrompt')" class="w-full" :disabled="locked" @update:model-value="patchMenu({ promptId: Number($event) })" /></UFormField>
              <UButton v-if="menu.promptId" type="button" color="neutral" variant="outline" icon="i-lucide-play" :label="t('telephony.ivr.prompts.listen')" :disabled="!hydrated" @click="emit('preview', menu.promptId)" />
              <div class="grid grid-cols-2 gap-2">
                <UFormField name="ivr-timeout" :label="t('telephony.ivr.timeout')"><UInput :model-value="menu.timeoutSeconds" type="number" dir="ltr" :min="2" :max="30" class="w-full" :disabled="locked" @update:model-value="patchMenu({ timeoutSeconds: Number($event) })" /></UFormField>
                <UFormField name="ivr-attempts" :label="t('telephony.ivr.attempts')"><UInput :model-value="menu.attempts" type="number" dir="ltr" :min="1" :max="3" class="w-full" :disabled="locked" @update:model-value="patchMenu({ attempts: Number($event) })" /></UFormField>
              </div>
              <SharedSubCard v-for="(option, index) in menu.options" :key="index" class="grid gap-2">
                <UFormField :name="`ivr-digit-${index}`" :label="t('telephony.ivr.digit')"><USelect :model-value="option.digit" :items="Array.from({ length: 10 }, (_, digit) => String(digit))" class="w-full" :disabled="locked" :data-testid="`ivr-option-digit-${index}`" @update:model-value="editOption(index, { digit: String($event) })" /></UFormField>
                <UFormField :name="`ivr-option-${index}-type`" :label="t('telephony.ivr.destination')"><USelect :model-value="option.destination.type" :items="optionTypes" class="w-full" :disabled="locked" :data-testid="`ivr-option-type-${index}`" @update:model-value="setOptionType(index, String($event))" /></UFormField>
                <template v-if="option.destination.type === 'menu'">
                  <UFormField :name="`ivr-option-${index}-menu`" :label="t('telephony.ivr.submenu')"><USelect :model-value="option.destination.menuKey" :items="submenuItems(index)" class="w-full" :disabled="locked" :data-testid="`ivr-option-menu-${index}`" @update:model-value="editOption(index, { destination: { type: 'menu', menuKey: String($event) } })" /></UFormField>
                  <UButton type="button" color="neutral" variant="link" icon="i-lucide-workflow" :label="t('telephony.ivr.openSubmenu')" :disabled="!hydrated" :data-testid="`ivr-open-submenu-${index}`" @click="openMenu(option.destination.menuKey)" />
                </template>
                <UFormField v-else-if="option.destination.type === 'extension'" :name="`ivr-option-${index}-extension`" :label="t('telephony.destination.extension')"><USelect :model-value="String(option.destination.extensionId || '')" :items="extensions" class="w-full" :disabled="locked" :data-testid="`ivr-option-extension-${index}`" @update:model-value="editOption(index, { destination: { type: 'extension', extensionId: Number($event) } })" /></UFormField>
                <UFormField v-else :name="`ivr-option-${index}-queue`" :label="t('telephony.destination.queue')"><USelect :model-value="String(option.destination.queueId || '')" :items="queues" class="w-full" :disabled="locked" :data-testid="`ivr-option-queue-${index}`" @update:model-value="editOption(index, { destination: { type: 'queue', queueId: Number($event) } })" /></UFormField>
                <UButton v-if="!readonly" type="button" color="error" variant="ghost" :label="t('telephony.ivr.removeOption')" :disabled="locked || menu.options.length <= 1" @click="patchMenu({ options: menu.options.filter((_, position) => position !== index) })" />
              </SharedSubCard>
              <UButton v-if="!readonly" type="button" color="neutral" variant="outline" icon="i-lucide-plus" :label="t('telephony.ivr.addOption')" :disabled="locked || menu.options.length >= 10" data-testid="ivr-add-option" @click="addOption" />
              <TelephonyDestinationField :model-value="asDraft(menu.fallback)" :types="queues.length ? ['extension', 'queue', 'hangup'] : ['extension', 'hangup']" :extensions="extensions" :queues="queues" :label="t('telephony.ivr.fallback')" name="ivr-fallback" :disabled="locked" @update:model-value="patchMenu({ fallback: asDestination($event) })" />
              <p class="text-xs text-muted">{{ t('telephony.ivr.fallbackHint') }}</p>
              <template v-if="protectedMenu"><p class="text-xs text-muted">{{ t('telephony.ivr.menuInUse') }}</p><ul class="list-inside list-disc text-xs text-muted"><li v-for="number in menuReferences" :key="number" dir="ltr">{{ number }}</li><li v-for="key in submenuReferences" :key="key">{{ modelValue.menus.find(item => item.key === key)?.name ?? active.menus.find(item => item.key === key)?.name }}</li></ul></template>
              <UButton v-if="!readonly" type="button" color="error" variant="outline" :label="t('telephony.ivr.removeMenu')" :disabled="locked || protectedMenu" data-testid="ivr-remove-menu" @click="removeMenu" />
            </template>
          </div>
        </SharedSubCard>
      </div>
    </SharedRecordSection>
    <SharedRecordSection v-else class="w-full max-w-5xl" variant="panel" :title="t('telephony.ivr.simulator')" :description="t('telephony.ivr.simulatorHint', { timezone: hours?.timezone ?? '' })">
      <div class="grid gap-(--liwan-gap-card) sm:grid-cols-2 lg:max-w-4xl">
        <UFormField name="simulate-number" :label="t('telephony.ivr.number')"><USelect v-model="simulator.did" :items="didItems" class="w-full" :disabled="!hydrated" /></UFormField>
        <UFormField name="simulate-date" :label="t('telephony.ivr.date')"><UInput v-model="simulator.date" data-testid="ivr-simulator-date" type="date" class="w-full" :disabled="!hydrated" /></UFormField>
        <UFormField name="simulate-time" :label="t('telephony.ivr.time')"><UInput v-model="simulator.time" data-testid="ivr-simulator-time" type="time" class="w-full" :disabled="!hydrated" /></UFormField>
        <UFormField name="simulate-digits" :label="t('telephony.ivr.simulatorDigits')" :description="t('telephony.ivr.digitsHelp')"><UInput v-model="simulator.digits" data-testid="ivr-simulator-digits" dir="ltr" class="w-full" :placeholder="t('telephony.ivr.digitsHint')" :disabled="!hydrated" /></UFormField>
      </div>
      <UFormField class="mt-4" name="simulate-missing-audio" :label="t('telephony.ivr.missingAudio')"><USwitch v-model="simulator.missingAudio" :disabled="!hydrated" :aria-label="t('telephony.ivr.missingAudio')" /></UFormField>
      <UFormField v-if="simulator.missingAudio" class="mt-4" name="simulate-media-menu" :label="t('telephony.ivr.mediaMenu')"><USelect v-model="simulator.mediaMenu" :items="[{ value: ':entry', label: t('telephony.ivr.entryMenu') }, ...modelValue.menus.map(item => ({ value: item.key, label: item.name }))]" class="w-full" :disabled="!hydrated" /></UFormField>
      <UAlert v-if="simulation" class="mt-4" color="neutral" variant="subtle" role="status" :title="t(`telephony.ivr.reason.${simulation.reason}`)" :description="destinationLabel(simulation.destination)" />
      <ol v-if="simulation?.path.length" class="mt-4 flex flex-wrap items-center gap-2" :aria-label="t('telephony.ivr.simulationPath')"><li v-for="(id, index) in simulation.path" :key="id"><UButton type="button" color="neutral" variant="soft" :label="`${index + 1}. ${simulationStepLabel(id)}`" :disabled="!hydrated" @click="selectSimulationStep(id)" /></li></ol>
    </SharedRecordSection>
  </div>
</template>
