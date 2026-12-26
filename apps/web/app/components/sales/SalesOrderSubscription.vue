<script setup lang="ts">
import type { SalesOrderSubscription, SalesSubscriptionTerms } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { formatCurrency } from '@/utils/formatCurrency'

// Subscription terms attached to a quotation (liwan_sales_subscriptions): cycle, first billing day, workspace
// administrator while still on the quotation, optional workspace address, the lines as the subscription takes them,
// any reason it cannot open now, and the link to the opened subscription once confirmed.
const props = defineProps<{
  terms: SalesSubscriptionTerms
  problem?: SalesOrderSubscription['problem']
  subscription?: SalesOrderSubscription['subscription']
  returnToDraftHint?: boolean
}>()

const { t, locale } = useI18n()

const SUBSCRIPTION_STATUS_TONE: Record<NonNullable<SalesOrderSubscription['subscription']>['status'], StatusTone> = {
  founding: 'info',
  active: 'success',
  suspended: 'warning',
  ended: 'neutral',
}

const cycleLabel = computed(() => t(`sales.subscription.cycle.${props.terms.cycle}`))
const money = (amount: number) => formatCurrency(amount, props.terms.currency, locale.value)
const number = (value: number) => new Intl.NumberFormat(locale.value === 'ar' ? 'ar-SA-u-nu-latn' : locale.value, { numberingSystem: 'latn' }).format(value)
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('sales.subscription.title')" data-testid="sales-subscription">
    <div class="grid gap-4">
      <UAlert
        v-if="props.problem"
        role="status"
        color="warning"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        :title="t('sales.subscription.problemTitle')"
        :description="t(`sales.subscription.reasons.${props.problem.reason}`)"
        data-testid="sales-subscription-problem"
      />
      <div v-if="props.subscription" class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1" data-testid="sales-subscription-opened">
        <span class="text-sm text-muted">{{ t('sales.subscription.openedSubscription') }}</span>
        <NuxtLink :to="`/subscriptions/${props.subscription.id}`" class="min-w-0 truncate font-semibold text-primary hover:underline" data-testid="sales-subscription-link">
          <bdi dir="ltr">{{ props.subscription.reference }}</bdi>
        </NuxtLink>
        <SharedStatusBadge :tone="SUBSCRIPTION_STATUS_TONE[props.subscription.status]" :label="t(`sales.subscription.status.${props.subscription.status}`)" size="sm" data-testid="sales-subscription-status" />
      </div>
      <p v-if="props.returnToDraftHint" class="text-sm text-muted" data-testid="sales-subscription-draft-hint">{{ t('sales.subscription.returnToDraftHint') }}</p>
      <dl class="liwan-auto-grid gap-x-6 gap-y-3" data-testid="sales-subscription-summary">
        <div class="grid gap-0.5">
          <dt class="text-sm text-muted">{{ t('sales.subscription.cycleLabel') }}</dt>
          <dd class="font-semibold text-highlighted" data-testid="sales-subscription-cycle">{{ cycleLabel }}</dd>
        </div>
        <div class="grid gap-0.5">
          <dt class="text-sm text-muted">{{ t('sales.subscription.foundingEnds') }}</dt>
          <dd class="font-semibold text-highlighted" data-testid="sales-subscription-founding-ends"><bdi dir="ltr" class="tabular-nums">{{ formatDate(props.terms.founding_ends_on) }}</bdi></dd>
        </div>
        <div v-if="props.terms.admin_name" class="grid gap-0.5" data-testid="sales-subscription-admin-name">
          <dt class="text-sm text-muted">{{ t('sales.subscription.adminName') }}</dt>
          <dd class="font-semibold text-highlighted"><bdi>{{ props.terms.admin_name }}</bdi></dd>
        </div>
        <div v-if="props.terms.admin_login" class="grid gap-0.5" data-testid="sales-subscription-admin-login">
          <dt class="text-sm text-muted">{{ t('sales.subscription.adminLogin') }}</dt>
          <dd class="font-semibold text-highlighted"><bdi dir="ltr">{{ props.terms.admin_login }}</bdi></dd>
        </div>
        <div v-if="props.terms.workspace_slug" class="grid gap-0.5" data-testid="sales-subscription-workspace-slug">
          <dt class="text-sm text-muted">{{ t('sales.subscription.workspaceSlug') }}</dt>
          <dd class="font-semibold text-highlighted"><bdi dir="ltr">{{ props.terms.workspace_slug }}</bdi></dd>
        </div>
      </dl>
      <div class="grid gap-2">
        <p class="text-sm font-medium text-highlighted">{{ t('sales.subscription.linesTitle') }}</p>
        <p v-if="!props.terms.lines.length" class="text-sm text-muted" data-testid="sales-subscription-lines-empty">{{ t('sales.subscription.linesEmpty') }}</p>
        <ul v-else class="divide-y divide-default" data-testid="sales-subscription-lines">
          <li v-for="line in props.terms.lines" :key="line.product_id" class="flex flex-wrap items-start justify-between gap-x-4 gap-y-1 py-2 first:pt-0 last:pb-0" :data-testid="`sales-subscription-line-${line.product_id}`">
            <p class="min-w-0 flex-1 text-sm font-medium text-highlighted"><bdi>{{ line.name }}</bdi></p>
            <p class="text-sm text-muted">
              <bdi dir="ltr" class="tabular-nums">{{ number(line.quantity) }}</bdi>
              ×
              <bdi dir="ltr" class="tabular-nums font-medium text-highlighted">{{ money(line.unit_price) }}</bdi>
              {{ t('sales.subscription.perCycleTaxExclusive', { cycle: cycleLabel }) }}
            </p>
          </li>
        </ul>
      </div>
      <div class="grid gap-1 text-sm text-muted">
        <p data-testid="sales-subscription-every-line-note">{{ t('sales.subscription.everyLineNote') }}</p>
        <p data-testid="sales-subscription-pdf-hint">{{ t('sales.subscription.pdfHint') }}</p>
      </div>
    </div>
  </SharedRecordSection>
</template>
