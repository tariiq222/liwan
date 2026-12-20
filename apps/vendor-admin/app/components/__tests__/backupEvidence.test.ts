import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import type { BackupStatus } from '@liwan/commercial-contracts'
import { renderSfc } from '../../../test/helpers/renderSfc'
import * as vendorTime from '../../utils/vendorTime'

const { vendor: { backupStatus } } = JSON.parse(readFileSync(new URL('../../../i18n/locales/ar/vendor.json', import.meta.url), 'utf8'))
function messages(prefix: string, tree: Record<string, unknown>): Record<string, string> {
  return Object.fromEntries(Object.entries(tree).flatMap(([key, value]) => typeof value === 'string'
    ? [[`${prefix}.${key}`, value]]
    : Object.entries(messages(`${prefix}.${key}`, value as Record<string, unknown>))))
}
const checkedAt = '2026-12-20T10:00:00.000Z'
const unknown: NonNullable<BackupStatus['control']>['scheduled'] = {
  state: 'unknown', reported_at: '2026-12-20T07:00:00.000Z', captured_at: null,
  outcome: 'unknown', daily: 'unknown', prune: 'unknown', storage: null, rpo_breached: null,
}
function render(props: Record<string, unknown>) {
  return renderSfc('components/vendor/BackupEvidence.vue', { checkedAt, scheduled: unknown, drill: null, manual: null, watch: null, ...props }, {}, {
    modules: { '@/utils/vendorTime': vendorTime },
    messages: messages('vendor.backupStatus', backupStatus ?? {}),
    stubs: { SharedStatusBadge: defineComponent({ props: ['tone', 'label'], setup: props => () => h('span', { 'data-tone': props.tone }, props.label) }) },
  })
}

describe('backup status evidence', () => {
  it('shows stale evidence as unknown while preserving the last report date', async () => {
    const html = await render({ section: 'scheduled' })
    expect(html).toContain('الحالة غير معروفة')
    expect(html).toContain('آخر تقرير')
    expect(html).toContain('20/12/2026')
    expect(html).not.toContain('اكتمل الالتقاط')
  })

  it('shows a held cycle and an overdue daily separately from the last off-site capture', async () => {
    const html = await render({ section: 'scheduled', scheduled: {
      ...unknown, state: 'reported', captured_at: '2026-12-20T08:30:00.000Z', storage: 'offsite',
      outcome: 'held', daily: 'owed', prune: 'failed', rpo_breached: true,
    } })
    for (const text of ['مؤجّل', 'خارج الخادم', '٩٠', 'مستحقة', 'تعذّر التنظيف', 'تجاوزت ساعة']) expect(html).toContain(text)
  })

  it('identifies manual copies as local and states when no local copy is recorded', async () => {
    const html = await render({ section: 'manual', manual: { backup_id: 'opaque', created_at: checkedAt } })
    expect(html).toContain('نسخة يدوية محلية')
    expect(html).not.toContain('خارج الخادم')
    expect(await render({ section: 'manual' })).toContain('لا توجد نسخة يدوية مسجّلة')
  })

  it('shows a failed drill with its own snapshot, completion date, and duration', async () => {
    const html = await render({ section: 'drill', drill: {
      finished_at: '2026-12-19T11:00:00.000Z', captured_at: '2026-12-18T12:00:00.000Z', elapsed_seconds: 73, verified: false,
    } })
    for (const text of ['فشلت التجربة', '19/12/2026', '18/12/2026', '٧٣']) expect(html).toContain(text)
  })
})

describe('independent backup watch', () => {
  it('shows the check date with an unknown verdict after the evidence expires', async () => {
    const html = await render({ section: 'watch', watch: { checked_at: '2026-12-19T11:00:00.000Z', status: 'unknown' } })
    expect(html).toContain('نتيجة المراقبة غير معروفة')
    expect(html).toContain('19/12/2026')
    expect(html).not.toContain('النسخة حديثة')
  })

  it('distinguishes absent evidence from an explicitly uncovered source', async () => {
    expect(await render({ section: 'watch' })).toContain('لا يتوفر تقرير مراقبة')
    const html = await render({ section: 'watch', watch: { checked_at: checkedAt, status: 'uncovered' } })
    expect(html).toContain('المصدر خارج تغطية المراقبة')
  })
})
