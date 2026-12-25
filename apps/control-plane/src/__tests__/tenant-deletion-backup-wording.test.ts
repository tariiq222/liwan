import { describe, expect, it } from 'vitest'
import { renderMail } from '../commercial/mail-layout.js'
import { tenantDeletionNotice } from '../commercial/tenant-deletion-notices.js'

const SNAPSHOT = {
  ar: 'عند تحديث النظام قد تُؤخذ نسخة كاملة مؤقتة من مساحة العمل وتبقى فترة بعد التحديث. إن حُذفت المساحة والنسخة قائمة، نحذف النسخة معها، ونرسل رسالة الاكتمال بعد أن نتحقق من زوالها.',
  en: 'When we update the system, a temporary full copy of the workspace may be made and kept for a while after the update. If the workspace is deleted while that copy exists, we delete the copy as well, and we send the completion mail after we have checked that the copy is gone.',
}
const ACCOUNT = {
  ar: 'أما سجلات حسابك في نظامنا فقد تبقى في نسخه الاحتياطية الداخلية بعد إزالتها منه، إلى أن تنتهي صلاحية تلك النسخ وفق جدول الاحتفاظ لدينا، وقد تبقى كذلك في نسخة التحديث المؤقتة حتى التحديث التالي أو التنظيف. ونسخ سجلات الحساب هذه ليس فيها شيء من محتوى مساحة العمل.',
  en: 'Our system\'s internal backups may still hold your account records after we remove them from it, until those backups expire under our retention schedule; a temporary update copy may also hold them until the next update or clean-up. The copies of these account records hold none of your workspace content.',
}
const SENTENCES = [SNAPSHOT.ar, SNAPSHOT.en, ACCOUNT.ar, ACCOUNT.en]
/** Why a hold was renewed names a backup the system was restored from: not a claim of deletion. */
const RESTORE_REASON = [/جدّدنا هذه المهلة[^\n]*/g, /We renewed this hold[^\n]*/g]
/** Backups named outside the two sentences and the restore reason: the notice says they are deleted. */
const CLAIM = /backups?|نسخ\S*\s+(ال)?احتياطية/i
const OVERCLAIM = /\beverything\b|\b(all|every)\b[^.\n]*\b(backups?|cop(y|ies))\b|\bno (copy|copies|backups?)\b[^.\n]*\bremains?\b|جميع[^.\n]*نسخ|كل ما(?![ا-ي])|كل النسخ|لا (تبقى|يبقى) (أي )?نسخ|نسخ[^.\n]*[0-9٠-٩]+ (ساع|يوم|أيام)/i
/** A count of hours or days; a date (yyyy-mm-dd) is not one. */
const PERIOD = /[0-9٠-٩]+[\s-]*(hours?|days?|ساعة|ساعات|يوم|أيام)/i
const ABOUT_COPIES = /cop(y|ies)|backups?|نسخ/i
const context = { name: 'Acme', due_on: '2027-02-10', final_at: '2027-02-13 09:00', renewal_outcome: 'cancelled', renewal_refusal: null }
const TYPES = ['requested', 'confirmed', 'reminder', 'withdrawn', 'due', 'last_call', 'hold_extended', 'deleting', 'deleted'] as const
const textOf = (type: (typeof TYPES)[number], reason?: 'restore') => renderMail(tenantDeletionNotice({ type, request_id: 'r', ...(reason ? { reason } : {}) }, context, 5)).text
const ALL = [...TYPES.map(type => [type, textOf(type)] as const), ['due (restore)', textOf('due', 'restore')] as const]

describe('what the deletion notices say about backups', () => {
  it('says what outlives the deletion wherever backups are claimed deleted', () => {
    for (const type of ['confirmed', 'reminder', 'due', 'deleted'] as const)
      for (const sentence of SENTENCES) expect(textOf(type), type).toContain(sentence)
  })

  it('never claims backups are deleted without both sentences', () => {
    for (const [type, text] of ALL) {
      const rest = [...SENTENCES, ...RESTORE_REASON].reduce<string>((left, part) => left.replaceAll(part, ''), text)
      if (!CLAIM.test(rest)) continue
      for (const sentence of SENTENCES) expect(text, type).toContain(sentence)
    }
  })

  it('never claims that everything or every backup is deleted', () => {
    for (const [type, text] of ALL) expect(text, type).not.toMatch(OVERCLAIM)
  })

  it('recognises an overclaim when it sees one', () => {
    for (const claim of ['All copies are gone within 24 hours.', 'No copy of your data remains.', 'لا تبقى أي نسخة من بياناتك.', 'تُحذف النسخ خلال 24 ساعة.'])
      expect(claim).toMatch(OVERCLAIM)
  })

  it('promises no period for the copies', () => {
    for (const sentence of SENTENCES) expect(sentence).not.toMatch(/[0-9٠-٩]/)
    for (const [type, text] of ALL)
      for (const sentence of text.split(/(?<=[.!?؟])\s+|\n/).filter(part => ABOUT_COPIES.test(part))) expect(sentence, type).not.toMatch(PERIOD)
  })

  it('opens the final mail by naming what was deleted and pointing to what remains', () => {
    const text = textOf('deleted')
    expect(text).toContain('حذفنا مساحة عمل Acme: قاعدة البيانات والملفات والنسخ الاحتياطية الخاصة بها. ما يبقى بعد ذلك موضّح أدناه.')
    expect(text).toContain('We have deleted the workspace Acme: its database, its files and its backups. What remains after that is explained below.')
  })
})
