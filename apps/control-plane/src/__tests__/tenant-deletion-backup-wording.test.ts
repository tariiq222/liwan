import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { CONTROL_BACKUP_RETENTION_DAYS } from '@liwan/commercial-contracts'
import { daysText } from '../commercial/billing-notices.js'
import { renderMail } from '../commercial/mail-layout.js'
import { tenantDeletionNotice } from '../commercial/tenant-deletion-notices.js'

const sentence = {
  ar: `أما سجلات حسابك في نظامنا فقد تبقى في نسخه الاحتياطية الداخلية حتى ${daysText(CONTROL_BACKUP_RETENTION_DAYS, 'ar')} بعد إزالتها منه ثم تنتهي، وليس فيها شيء من محتوى مساحة العمل.`,
  en: `Our system's internal backups may keep your account records for up to ${daysText(CONTROL_BACKUP_RETENTION_DAYS, 'en')} after we remove them from it; they then expire. They hold none of your workspace content.`,
}
/** A claim that backups are deleted, in either language. */
const CLAIM = /\bbackups\b|نسخها الاحتياطية|النسخ الاحتياطية/
const context = { name: 'Acme', due_on: '2027-02-10', final_at: '2027-02-13 09:00', renewal_outcome: 'cancelled', renewal_refusal: null }
const textOf = (type: Parameters<typeof tenantDeletionNotice>[0]['type']) => renderMail(tenantDeletionNotice({ type, request_id: 'r' }, context, 5)).text
const TYPES = ['requested', 'confirmed', 'reminder', 'withdrawn', 'due', 'last_call', 'hold_extended', 'deleting', 'deleted'] as const

describe('what the deletion notices say about backups', () => {
  it('says how long the account records stay in our backups wherever backups are claimed deleted', () => {
    for (const type of ['confirmed', 'reminder', 'due', 'deleted'] as const) {
      expect(textOf(type), type).toContain(sentence.ar)
      expect(textOf(type), type).toContain(sentence.en)
    }
  })

  it('never claims backups are deleted without that sentence', () => {
    for (const type of TYPES) {
      const text = textOf(type)
      if (!CLAIM.test(text.replace(sentence.ar, '').replace(sentence.en, ''))) continue
      expect(text, type).toContain(sentence.ar)
      expect(text, type).toContain(sentence.en)
    }
  })

  it('names the retention the backup pipeline applies', () => {
    const capture = readFileSync(new URL('../../../../deploy/backup/capture.py', import.meta.url), 'utf8')
    const days = (name: string) => Number(capture.match(new RegExp(`^${name} = (\\d+)$`, 'm'))?.[1])
    expect(CONTROL_BACKUP_RETENTION_DAYS).toBe(days('DAILY_KEEP_DAYS'))
    expect(days('DAILY_KEEP_DAYS')).toBeGreaterThanOrEqual(days('HOURLY_KEEP_DAYS'))
  })
})
