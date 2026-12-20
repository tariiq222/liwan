import type { AiThreadItem } from '@/composables/useAiRun'

/** The index of the newest confirm or draft card still waiting for a decision, or -1: only that one is the page's `action` block. */
export function latestPendingIndex(items: readonly AiThreadItem[]): number {
  return items.findLastIndex(item => (item.kind === 'confirm' || item.kind === 'draft') && item.state === 'pending')
}

/** The sentence of a tool, confirm or draft item in the interface language; null when Odoo could not describe the call (the card then shows no details and cannot be approved). */
export const itemSummary = (item: { summaryAr: string | null; summaryEn: string | null }, locale: string): string | null => (locale === 'en' ? item.summaryEn : item.summaryAr)
