<script setup lang="ts">
import type { InboxAutoContent, InboxRule, InboxRuleTestResult } from '@liwan/contracts'
import { formatFlowRuleCondition, moveRuleId, ruleReplyPreview } from '@/composables/inbox/inboxAutomation'
import { useInboxFlowsEnabled } from '@/composables/inbox/inboxFeatures'
import { INBOX_PRIORITY_TONE } from '@/composables/inbox/inboxPresentation'
import { useDeleteInboxRule, useInboxRules, useReorderInboxRules, useSaveInboxRule } from '@/composables/inbox/useInboxAutomation'
import { useInboxFlowsByIds } from '@/composables/inbox/useInboxFlows'

// The automation rules as a vertical decision flowchart: customer message trigger -> working hours gate -> ordered
// IF -> THEN rule nodes with stop/continue connectors -> team inbox handoff. When a simulation runs in the tester
// below, the matching path lights up across the flowchart.
const props = defineProps<{ testResult?: InboxRuleTestResult | null }>()
const emit = defineEmits<{ clearTest: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { can } = useAccess()
const manage = computed(() => can('inbox.automation.manage'))
const { data, isLoading, error, refetch } = useInboxRules()
const { mutate: reorder, isPending: reordering } = useReorderInboxRules()
const { mutate: patch, isPending: patching } = useSaveInboxRule()
const { mutate: remove, isPending: removing } = useDeleteInboxRule()
const items = computed(() => data.value?.items ?? [])
const flowsOn = useInboxFlowsEnabled()
const conditionFlowIds = computed(() => (
  flowsOn.value
    ? items.value.filter(rule => rule.flow && rule.flow_field_key).map(rule => rule.flow!.id)
    : []
))
const conditionFlows = useInboxFlowsByIds(conditionFlowIds)
const flowCondition = (rule: InboxRule) => formatFlowRuleCondition(rule, rule.flow ? conditionFlows.value.get(rule.flow.id) : null, t)
const flowConditionText = (rule: InboxRule) => {
  const condition = flowCondition(rule)
  return condition ? t('inbox.automation.flow.flowFieldCondition', { field: condition.fieldLabel, value: condition.answerLabel }) : null
}
const locked = computed(() => !hydrated.value || reordering.value || patching.value || removing.value)
const deleting = ref<InboxRule | null>(null)
const matchedIds = computed(() => new Set((props.testResult?.rules ?? []).map(item => item.id)))
const fail = (e: unknown) => toast.add({ title: e instanceof Error ? e.message : t('errors.generic'), color: 'error' })

function move(rule: InboxRule, step: -1 | 1) {
  const ids = moveRuleId(items.value.map(item => item.id), rule.id, step)
  reorder(ids, { onError: fail })
}
function toggle(rule: InboxRule, active: boolean) {
  patch({ id: rule.id, body: { active } }, { onError: fail })
}
function confirmDelete() {
  if (!deleting.value) return
  remove(deleting.value.id, { onSuccess: () => { deleting.value = null }, onError: fail })
}
function matchSummary(rule: InboxRule): string {
  const base = t(`inbox.automation.rules.match.${rule.match_kind}`)
  if (rule.keywords.length) return `${base}: ${joinList(rule.keywords, t)}`
  if (rule.option_id) return `${base}: ${rule.option_id}`
  if (rule.flow) {
    const condition = flowConditionText(rule)
    return `${base}: ${condition ? `${rule.flow.name} · ${condition}` : rule.flow.name}`
  }
  return base
}
const summary = (rule: InboxRule) => [
  matchSummary(rule),
  rule.channel?.name ?? t('inbox.automation.rules.anyChannel'),
  ...(rule.hours !== 'any' ? [t(`inbox.automation.rules.hours.${rule.hours}`)] : []),
].join(' · ')
const replyPreview = (content: InboxAutoContent) => ruleReplyPreview(content)
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('inbox.automation.rules.title')" :description="t('inbox.automation.rules.hint')">
    <template #actions>
      <UButton
        v-if="props.testResult"
        type="button"
        color="neutral"
        variant="outline"
        icon="i-lucide-x"
        :label="t('inbox.automation.flow.clearTest')"
        data-testid="inbox-rule-clear-test"
        @click="emit('clearTest')"
      />
      <UButton v-if="manage" to="/inbox/rules/new" icon="i-lucide-plus" :disabled="!hydrated" :label="t('inbox.automation.rules.add')" data-testid="inbox-rule-add" />
    </template>

    <SharedLoadingSkeleton v-if="isLoading" class="m-4" />
    <SharedPageState v-else-if="error" class="m-4" :error="error" @retry="refetch()" />
    <div v-else class="rounded-card bg-(--liwan-sidebar) p-4 sm:p-6 dark:bg-(--liwan-canvas)">
      <div class="mx-auto flex max-w-4xl flex-col items-center">
        <!-- Start trigger node -->
        <div
          class="flex items-center gap-3 rounded-card border bg-default px-4 py-3 transition-colors"
          :class="props.testResult ? 'border-primary ring-2 ring-primary/15' : 'border-default'"
        >
          <span class="flex size-9 shrink-0 items-center justify-center rounded-tile bg-primary/10 text-primary">
            <UIcon name="i-lucide-message-square-plus" class="size-5" aria-hidden="true" />
          </span>
          <div class="min-w-0">
            <p class="text-sm font-semibold text-highlighted">{{ t('inbox.automation.flow.startTitle') }}</p>
            <p class="text-xs text-muted">{{ t('inbox.automation.flow.startHint') }}</p>
          </div>
        </div>

        <div class="flex flex-col items-center" aria-hidden="true">
          <span class="h-5 w-0.5 bg-(--ui-border-accented)" />
          <UIcon name="i-lucide-chevron-down" class="-mt-1.5 size-4 text-muted" />
        </div>

        <!-- Working hours & automatic messages gate -->
        <div
          class="w-full max-w-2xl rounded-card border bg-default px-4 py-3 transition-colors"
          :class="props.testResult ? 'border-primary/60' : 'border-default'"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex min-w-0 items-center gap-3">
              <span class="flex size-8 shrink-0 items-center justify-center rounded-tile bg-elevated text-muted">
                <UIcon name="i-lucide-clock" class="size-4" aria-hidden="true" />
              </span>
              <p class="min-w-0 truncate text-sm font-semibold text-highlighted">{{ t('inbox.automation.flow.hoursTitle') }}</p>
            </div>
            <UButton v-if="manage" to="/settings/apps/inbox/working-hours" color="neutral" variant="ghost" size="xs" icon="i-lucide-settings-2" :label="t('inbox.automation.flow.editHours')" />
          </div>
          <div class="mt-2.5 flex flex-wrap items-center gap-2 text-xs">
            <span
              class="inline-flex items-center gap-1.5 rounded-inner border px-2.5 py-1 transition-colors"
              :class="props.testResult?.inside_hours === true ? 'border-primary bg-primary/10 font-medium text-highlighted' : 'border-default bg-elevated/50 text-muted'"
            >
              <UIcon name="i-lucide-sun" class="size-3.5 shrink-0" aria-hidden="true" />
              <span>{{ t('inbox.automation.test.inside') }}</span>
              <span aria-hidden="true">·</span>
              <span>{{ t('inbox.automation.test.auto.welcome') }}</span>
            </span>
            <span
              class="inline-flex items-center gap-1.5 rounded-inner border px-2.5 py-1 transition-colors"
              :class="props.testResult?.inside_hours === false ? 'border-status-warning bg-status-warning-soft font-medium text-status-warning-foreground' : 'border-default bg-elevated/50 text-muted'"
            >
              <UIcon name="i-lucide-moon" class="size-3.5 shrink-0" aria-hidden="true" />
              <span>{{ t('inbox.automation.test.outside') }}</span>
              <span aria-hidden="true">·</span>
              <span>{{ t('inbox.automation.test.auto.away') }}</span>
            </span>
            <SharedStatusBadge
              v-if="props.testResult?.auto_message"
              size="sm"
              tone="success"
              :label="t(`inbox.automation.test.auto.${props.testResult.auto_message}`)"
            />
          </div>
        </div>

        <div class="flex flex-col items-center" aria-hidden="true">
          <span class="h-5 w-0.5 bg-(--ui-border-accented)" />
          <UIcon name="i-lucide-chevron-down" class="-mt-1.5 size-4 text-muted" />
        </div>

        <!-- Empty rules node -->
        <div
          v-if="!items.length"
          class="flex w-full max-w-2xl flex-col items-center gap-1.5 rounded-card border border-dashed border-default bg-default/80 p-6 text-center"
          data-testid="inbox-rules-empty"
        >
          <span class="flex size-10 items-center justify-center rounded-tile bg-elevated text-muted">
            <UIcon name="i-lucide-git-branch" class="size-5" aria-hidden="true" />
          </span>
          <p class="text-sm font-medium text-highlighted">{{ t('inbox.automation.rules.empty') }}</p>
          <p class="max-w-md text-xs text-muted">{{ t('inbox.automation.flow.emptyHint') }}</p>
        </div>

        <!-- Ordered rule nodes -->
        <ol v-else class="flex w-full flex-col items-center" :aria-label="t('inbox.automation.rules.title')">
          <li
            v-for="(rule, index) in items"
            :key="rule.id"
            class="flex w-full flex-col items-center"
            :data-testid="`inbox-rule-${rule.id}`"
          >
            <div
              class="w-full rounded-card border bg-default transition-colors"
              :class="[
                matchedIds.has(rule.id)
                  ? 'border-primary ring-2 ring-primary/20'
                  : props.testResult
                    ? 'border-default opacity-60'
                    : !rule.active
                      ? 'border-dashed border-default bg-default/75'
                      : 'border-default',
              ]"
            >
              <!-- Node header -->
              <div class="flex flex-wrap items-center justify-between gap-2 border-b border-default px-4 py-2.5">
                <div class="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                  <span
                    class="flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold tabular-nums"
                    :class="matchedIds.has(rule.id) ? 'bg-primary text-primary-foreground' : rule.active ? 'bg-primary/10 text-primary' : 'bg-elevated text-muted'"
                    aria-hidden="true"
                  >{{ index + 1 }}</span>
                  <NuxtLink
                    :to="`/inbox/rules/${rule.id}`"
                    :title="summary(rule)"
                    class="min-w-0 truncate text-sm font-semibold text-highlighted hover:text-primary focus-visible:outline-2 focus-visible:outline-primary"
                    :class="{ 'text-muted': !rule.active }"
                  >{{ rule.name }}</NuxtLink>
                  <span class="inline-flex items-center gap-1 rounded-inner bg-elevated px-2 py-0.5 text-xs text-muted">
                    <UIcon name="i-lucide-radio" class="size-3 shrink-0" aria-hidden="true" />
                    {{ rule.channel?.name ?? t('inbox.automation.rules.anyChannel') }}
                  </span>
                  <span v-if="rule.hours !== 'any'" class="inline-flex items-center gap-1 rounded-inner bg-elevated px-2 py-0.5 text-xs text-muted">
                    <UIcon name="i-lucide-clock" class="size-3 shrink-0" aria-hidden="true" />
                    {{ t(`inbox.automation.rules.hours.${rule.hours}`) }}
                  </span>
                  <SharedStatusBadge v-if="matchedIds.has(rule.id)" size="sm" tone="success" :label="t('inbox.automation.flow.matched')" />
                  <SharedStatusBadge v-else-if="!rule.active" size="sm" tone="neutral" :label="t('inbox.automation.flow.paused')" />
                </div>
                <div class="flex shrink-0 items-center gap-1">
                  <USwitch :model-value="rule.active" :aria-label="t('inbox.automation.rules.toggle', { name: rule.name })" :disabled="locked || !manage" @update:model-value="toggle(rule, $event)" />
                  <template v-if="manage">
                    <UButton type="button" color="neutral" variant="ghost" square icon="i-lucide-arrow-up" :disabled="locked || index === 0" :aria-label="t('inbox.automation.rules.moveUp', { name: rule.name })" :data-testid="`inbox-rule-up-${rule.id}`" @click="move(rule, -1)" />
                    <UButton type="button" color="neutral" variant="ghost" square icon="i-lucide-arrow-down" :disabled="locked || index === items.length - 1" :aria-label="t('inbox.automation.rules.moveDown', { name: rule.name })" :data-testid="`inbox-rule-down-${rule.id}`" @click="move(rule, 1)" />
                    <UButton :to="`/inbox/rules/${rule.id}`" color="neutral" variant="ghost" square icon="i-lucide-pencil" :aria-label="t('app.edit')" />
                    <UButton type="button" color="error" variant="ghost" square icon="i-lucide-trash-2" :disabled="locked" :aria-label="t('inbox.settings.remove', { name: rule.name })" :data-testid="`inbox-rule-delete-${rule.id}`" @click="deleting = rule" />
                  </template>
                </div>
              </div>

              <!-- Node body: IF -> THEN -->
              <div class="flex flex-col gap-3 p-4 md:flex-row md:items-stretch">
                <!-- Condition card -->
                <div class="flex flex-1 flex-col gap-2 rounded-control border border-default bg-elevated/40 p-3">
                  <p class="flex items-center gap-1.5 text-xs font-semibold text-muted">
                    <UIcon name="i-lucide-filter" class="size-3.5 shrink-0" aria-hidden="true" />
                    {{ t('inbox.automation.flow.ifLabel') }}
                  </p>
                  <p class="text-sm font-medium text-highlighted">{{ t(`inbox.automation.rules.match.${rule.match_kind}`) }}</p>
                  <div v-if="rule.keywords.length" class="flex flex-wrap gap-1.5">
                    <span
                      v-for="keyword in rule.keywords"
                      :key="keyword"
                      class="rounded-inner bg-default px-2 py-0.5 text-xs font-medium text-highlighted ring-1 ring-default"
                    >{{ keyword }}</span>
                  </div>
                  <div v-else-if="rule.option_id" class="flex flex-wrap gap-1.5">
                    <span class="inline-flex items-center gap-1.5 rounded-inner bg-default px-2 py-0.5 text-xs font-medium text-highlighted ring-1 ring-default">
                      <UIcon name="i-lucide-mouse-pointer-click" class="size-3.5 shrink-0 text-muted" aria-hidden="true" />
                      <bdi dir="ltr">{{ rule.option_id }}</bdi>
                    </span>
                  </div>
                  <div v-else-if="rule.flow" class="flex flex-wrap items-center gap-1.5">
                    <span class="inline-flex items-center gap-1.5 rounded-inner bg-default px-2 py-0.5 text-xs font-medium text-highlighted ring-1 ring-default">
                      <UIcon name="i-lucide-clipboard-list" class="size-3.5 shrink-0 text-muted" aria-hidden="true" />
                      {{ t('inbox.automation.flow.flowName', { name: rule.flow.name }) }}
                    </span>
                    <template v-if="flowConditionText(rule)">
                      <UIcon name="i-lucide-arrow-right" class="size-3.5 shrink-0 text-muted rtl:rotate-180" aria-hidden="true" />
                      <span
                        class="inline-flex items-center gap-1 rounded-inner bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary ring-1 ring-primary/20"
                        data-testid="inbox-rule-flow-condition"
                      >
                        {{ flowConditionText(rule) }}
                      </span>
                    </template>
                  </div>
                </div>

                <!-- Center connector arrow -->
                <div class="flex shrink-0 items-center justify-center" aria-hidden="true">
                  <span
                    class="flex size-7 items-center justify-center rounded-full transition-colors"
                    :class="matchedIds.has(rule.id) ? 'bg-primary/15 text-primary' : 'bg-elevated text-muted'"
                  >
                    <UIcon name="i-lucide-arrow-down" class="size-4 md:hidden" />
                    <UIcon name="i-lucide-arrow-right" class="hidden size-4 md:block rtl:rotate-180" />
                  </span>
                </div>

                <!-- Actions card -->
                <div class="flex flex-[1.35] flex-col gap-2 rounded-control border border-default bg-elevated/40 p-3">
                  <p class="flex items-center gap-1.5 text-xs font-semibold text-muted">
                    <UIcon name="i-lucide-zap" class="size-3.5 shrink-0" aria-hidden="true" />
                    {{ t('inbox.automation.flow.thenLabel') }}
                  </p>
                  <div class="flex flex-col gap-2 text-sm">
                    <div v-if="rule.reply" class="flex items-start gap-2">
                      <UIcon name="i-lucide-message-square-reply" class="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" />
                      <div class="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
                        <span v-if="replyPreview(rule.reply).text" class="line-clamp-2 text-highlighted">{{ replyPreview(rule.reply).text }}</span>
                        <SharedStatusBadge
                          v-if="replyPreview(rule.reply).kind === 'interactive'"
                          size="sm"
                          tone="info"
                          :label="t('inbox.automation.flow.interactiveReply')"
                        />
                        <SharedStatusBadge
                          v-else-if="replyPreview(rule.reply).kind === 'commerce'"
                          size="sm"
                          tone="info"
                          :label="t('inbox.automation.flow.commerceReply')"
                        />
                      </div>
                    </div>
                    <div v-if="rule.department" class="flex items-center gap-2 text-muted">
                      <UIcon name="i-lucide-network" class="size-4 shrink-0" aria-hidden="true" />
                      <span>{{ t('inbox.automation.rules.actions.department') }}: <strong class="font-medium text-highlighted">{{ rule.department.name }}</strong></span>
                    </div>
                    <div v-if="rule.assignee" class="flex items-center gap-2 text-muted">
                      <UIcon name="i-lucide-user-round-check" class="size-4 shrink-0" aria-hidden="true" />
                      <span>{{ t('inbox.automation.rules.actions.assignee') }}: <strong class="font-medium text-highlighted">{{ rule.assignee.name }}</strong></span>
                    </div>
                    <div v-if="rule.tags.length" class="flex items-center gap-2">
                      <UIcon name="i-lucide-tags" class="size-4 shrink-0 text-muted" aria-hidden="true" />
                      <div class="flex flex-wrap gap-1">
                        <SharedStatusBadge v-for="tag in rule.tags" :key="tag.id" size="sm" tone="neutral" :label="tag.name" />
                      </div>
                    </div>
                    <div v-if="rule.priority" class="flex items-center gap-2 text-muted">
                      <UIcon name="i-lucide-flag" class="size-4 shrink-0" aria-hidden="true" />
                      <span>{{ t('inbox.automation.rules.actions.priority') }}:</span>
                      <SharedStatusBadge size="sm" :tone="INBOX_PRIORITY_TONE[rule.priority] ?? 'neutral'" :label="t(`inbox.priorities.${rule.priority}`)" />
                    </div>
                    <div v-if="rule.resolve" class="flex items-center gap-2 text-highlighted">
                      <UIcon name="i-lucide-circle-check" class="size-4 shrink-0 text-status-success-foreground" aria-hidden="true" />
                      <span>{{ t('inbox.automation.rules.resolveAction') }}</span>
                    </div>
                  </div>
                </div>
              </div>

              <!-- Inline delete confirmation -->
              <div v-if="deleting?.id === rule.id" class="border-t border-default p-4">
                <SharedInlineConfirm
                  :title="t('inbox.automation.rules.deleteTitle', { name: rule.name })"
                  :description="t('inbox.automation.rules.deleteDescription')"
                  :confirm-label="t('inbox.settings.delete')"
                  :pending="removing"
                  @confirm="confirmDelete"
                  @cancel="deleting = null"
                />
              </div>
            </div>

            <!-- Branch connector below rule card -->
            <div class="flex flex-col items-center py-0.5">
              <span class="h-3 w-0.5 bg-(--ui-border-accented)" aria-hidden="true" />
              <div class="inline-flex flex-wrap items-center justify-center gap-x-3 gap-y-1 rounded-control border border-default bg-default px-3 py-1 text-xs">
                <template v-if="rule.stop">
                  <span class="inline-flex items-center gap-1 font-medium text-status-warning-foreground">
                    <UIcon name="i-lucide-circle-stop" class="size-3.5 shrink-0" aria-hidden="true" />
                    {{ t('inbox.automation.flow.stopMatch') }}
                  </span>
                  <span class="text-muted" aria-hidden="true">·</span>
                  <span class="inline-flex items-center gap-1 text-muted">
                    <UIcon name="i-lucide-arrow-down" class="size-3.5 shrink-0" aria-hidden="true" />
                    {{ t('inbox.automation.flow.noMatchNext') }}
                  </span>
                </template>
                <span v-else class="inline-flex items-center gap-1 font-medium text-status-info-foreground">
                  <UIcon name="i-lucide-git-commit-vertical" class="size-3.5 shrink-0" aria-hidden="true" />
                  {{ t('inbox.automation.flow.continueNext') }}
                </span>
              </div>
              <span class="h-3 w-0.5 bg-(--ui-border-accented)" aria-hidden="true" />
              <UIcon name="i-lucide-chevron-down" class="-mt-1.5 size-4 text-muted" aria-hidden="true" />
            </div>
          </li>
        </ol>

        <div v-if="!items.length" class="flex flex-col items-center" aria-hidden="true">
          <span class="h-5 w-0.5 bg-(--ui-border-accented)" />
          <UIcon name="i-lucide-chevron-down" class="-mt-1.5 size-4 text-muted" />
        </div>

        <!-- End / team handoff node -->
        <div class="flex w-full max-w-2xl flex-wrap items-center justify-between gap-3 rounded-card border border-default bg-default px-4 py-3">
          <div class="flex min-w-0 items-center gap-3">
            <span class="flex size-9 shrink-0 items-center justify-center rounded-tile bg-elevated text-muted">
              <UIcon name="i-lucide-users" class="size-5" aria-hidden="true" />
            </span>
            <div class="min-w-0">
              <p class="text-sm font-semibold text-highlighted">{{ t('inbox.automation.flow.endTitle') }}</p>
              <p class="text-xs text-muted">{{ t('inbox.automation.flow.endHint') }}</p>
            </div>
          </div>
          <UButton v-if="manage" to="/inbox/rules/new" color="neutral" variant="outline" size="sm" icon="i-lucide-plus" :disabled="!hydrated" :label="t('inbox.automation.rules.add')" />
        </div>
      </div>
    </div>
  </SharedRecordSection>
</template>
