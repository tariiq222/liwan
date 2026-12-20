import { describe, expect, it } from 'vitest'
import type { AiThreadItem } from '@/composables/useAiRun'
import { itemSummary, latestPendingIndex } from '../aiThread'

const summary = { summaryAr: 'أ', summaryEn: 'a' }
const confirm = (state: 'pending' | 'approved' | 'rejected'): AiThreadItem => ({ kind: 'confirm', callId: 'c', tool: 't', toolKind: 'write_light', input: {}, ...summary, state })
const draft = (state: 'pending' | 'approved' | 'rejected'): AiThreadItem => ({ kind: 'draft', callId: 'd', tool: 't', payload: {}, ...summary, state })

describe('latestPendingIndex', () => {
  it('is -1 when no card is waiting', () => {
    expect(latestPendingIndex([])).toBe(-1)
    expect(latestPendingIndex([{ kind: 'user', text: 'hi' }, confirm('approved'), draft('rejected')])).toBe(-1)
  })

  it('picks the newest pending card, confirm or draft', () => {
    expect(latestPendingIndex([confirm('pending'), draft('pending')])).toBe(1)
    expect(latestPendingIndex([draft('pending'), confirm('pending'), { kind: 'user', text: 'x' }])).toBe(1)
  })

  it('skips resolved cards after a pending one', () => {
    expect(latestPendingIndex([confirm('pending'), draft('approved')])).toBe(0)
  })
})

describe('itemSummary', () => {
  it('reads the sentence of the interface language', () => {
    expect(itemSummary(summary, 'ar')).toBe('أ')
    expect(itemSummary(summary, 'en')).toBe('a')
  })

  it('stays null when Odoo could not describe the call, never a tool name', () => {
    expect(itemSummary({ summaryAr: null, summaryEn: null }, 'ar')).toBeNull()
    expect(itemSummary({ summaryAr: null, summaryEn: null }, 'en')).toBeNull()
  })
})
