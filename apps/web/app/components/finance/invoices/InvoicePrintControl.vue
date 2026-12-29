<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

const props = defineProps<{ pdfHref: string }>()
const { t } = useI18n()
const hydrated = useHydrated()
const papers = ['a4', '80', '58'] as const
type Paper = typeof papers[number]
const storageKey = 'liwan.invoice-print-paper.v1'
const paper = ref<Paper>('a4')
const href = (size: Paper) => `${props.pdfHref}?paper=${size}&inline=1`

onMounted(() => {
  try {
    const saved = localStorage.getItem(storageKey)
    const storedPaper = papers.find(size => size === saved)
    if (storedPaper) paper.value = storedPaper
  } catch {
    // Browser storage may be disabled; A4 stays available for this visit.
    return
  }
})
function choose(size: Paper) {
  paper.value = size
  try {
    localStorage.setItem(storageKey, size)
  } catch {
    // A blocked write keeps this choice in memory; it must never block the native PDF link.
    return
  }
}
const choices = computed(() => papers.map(size => ({
  label: t(`financeDocuments.print.paper.${size}`),
  icon: paper.value === size ? 'i-lucide-check' : 'i-lucide-file',
  href: href(size),
  external: true,
  target: '_blank',
  rel: 'noopener',
  onSelect: () => choose(size),
})))
</script>

<template>
  <UFieldGroup>
    <UButton
      color="neutral"
      variant="outline"
      icon="i-lucide-printer"
      :href="href(paper)"
      external
      target="_blank"
      rel="noopener"
      :label="t('financeDocuments.print.current', { paper: t(`financeDocuments.print.paper.${paper}`) })"
      :disabled="!hydrated"
      data-testid="finance-invoice-print"
    />
    <UDropdownMenu :items="choices" :content="{ align: 'end' }" :disabled="!hydrated">
      <UButton color="neutral" variant="outline" icon="i-lucide-chevron-down" :aria-label="t('financeDocuments.print.choose')" :disabled="!hydrated" data-testid="finance-invoice-print-choices" />
      <template #content-bottom>
        <p class="max-w-64 px-3 py-2 text-xs text-muted">{{ t('financeDocuments.print.hint') }}</p>
      </template>
    </UDropdownMenu>
  </UFieldGroup>
</template>
