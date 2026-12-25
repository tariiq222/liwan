import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { normalizeDigits } from '../../../utils/moneyInput'
import { deletionErrorKey } from '../../../utils/subscription'

const WINDOW_DAYS = 90 // the window the panel names; the component reads it from the contract, which pins the decided value
const component = resolve(__dirname, '../DeleteWorkspacePanel.vue')
const root = resolve(__dirname, '../../../..')
const locale = (lang: 'ar' | 'en') => JSON.parse(readFileSync(resolve(root, `i18n/locales/${lang}/subscription.json`), 'utf8')).subscription.deletion as Record<string, unknown>
const flatten = (value: Record<string, unknown>, prefix: string): Record<string, string> => Object.fromEntries(Object.entries(value).flatMap(([key, item]) =>
  typeof item === 'object' ? Object.entries(flatten(item as Record<string, unknown>, `${prefix}${key}.`)) : [[`${prefix}${key}`, String(item)]]))
const messages = flatten(locale('en'), 'subscription.deletion.')
const Field = Vue.defineComponent({ props: { label: String }, setup: (p, { slots }) => () => Vue.h('label', [p.label, slots.default?.()]) })
const Input = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('input', attrs) })
const render = (props: Record<string, unknown>) => renderShared(component, { hydrated: true, ...props }, {},
  { messages, modules: { '@/utils/moneyInput': { normalizeDigits }, '@liwan/commercial-contracts': { TENANT_DELETION_WINDOW_DAYS: WINDOW_DAYS, daysBetween: (from: string, to: string) => Math.round((Date.parse(to) - Date.parse(from)) / 86_400_000), riyadhDate: (value: string | Date) => new Date(value).toISOString().slice(0, 10) }, '@liwan/ui/app/utils/formatDate': { formatDate: (value: string) => value.slice(0, 10), formatDateTime: (value: string) => value.slice(0, 16).replace('T', ' ') } }, stubs: { UFormField: Field, UInput: Input }, globals: { ref: Vue.ref, computed: Vue.computed, onMounted: Vue.onMounted } })
const requested = { state: 'requested', requested_at: '2026-11-20T09:00:00.000Z', code_expires_at: '2026-11-20T09:15:00.000Z', confirmed_at: null, due_at: null, hold_until: null, can_withdraw: true }
const confirmed = { state: 'confirmed', requested_at: '2026-11-20T09:00:00.000Z', code_expires_at: null, confirmed_at: '2026-11-20T09:05:00.000Z', due_at: '2027-02-18T09:05:00.000Z', hold_until: null, can_withdraw: true }

describe('DeleteWorkspacePanel', () => {
  it('explains what is deleted and kept, the withdrawal window and the stopped renewal, with one request button', async () => {
    const html = await render({ deletion: null })
    for (const key of ['deletes', 'keeps', 'renewal', 'requestHint']) expect(html).toContain(messages[`subscription.deletion.${key}`])
    const windowPlural = messages['subscription.deletion.window']!.split(' | ')[1]!.replace('{days}', String(WINDOW_DAYS))
    expect(html).toContain(windowPlural)
    expect(html).toContain('data-testid="request-deletion"')
    expect(html).not.toContain('data-testid="confirm-deletion"')
  })
  it('asks for the code and the exact company name once the code is sent, and lets the user ask again or cancel', async () => {
    const html = await render({ deletion: requested })
    expect(html).toContain(messages['subscription.deletion.codeLabel'])
    expect(html).toContain(messages['subscription.deletion.nameLabel'])
    expect(html).toContain(messages['subscription.deletion.nameHint'])
    for (const id of ['confirm-deletion', 'resend-code', 'cancel-request']) expect(html).toContain(`data-testid="${id}"`)
    expect(html).not.toContain('data-testid="request-deletion"')
  })
  it('shows the scheduled date, says nothing is deleted yet and offers to withdraw', async () => {
    const html = await render({ deletion: confirmed })
    expect(html).toContain('data-testid="deletion-scheduled"')
    expect(html).toContain('Nothing has been deleted yet')
    expect(html).toContain('data-testid="withdraw-deletion"')
    expect(html).toContain(messages['subscription.deletion.withdrawNote'])
  })
  it('says what outlives the deletion, the update snapshot first, before confirming and while scheduled', async () => {
    // The rendered markup escapes apostrophes, so the account sentence is matched from after its one.
    const snapshot = messages['subscription.deletion.snapshotCopy']!
    const account = messages['subscription.deletion.accountBackups']!.split("'s ")[1]!
    for (const deletion of [null, requested, confirmed]) {
      const html = await render({ deletion })
      expect(html).toContain(snapshot)
      expect(html).toContain(account)
      expect(html.indexOf(snapshot)).toBeLessThan(html.indexOf(account))
    }
  })
  it('shows the final hold with its end date and time, says the workspace still works and offers to withdraw', async () => {
    const html = await render({ deletion: { ...confirmed, state: 'due', hold_until: '2027-02-21T09:05:00.000Z', can_withdraw: true } })
    expect(html).toContain('data-testid="deletion-hold"')
    expect(html).toContain('Final hold: your workspace is deleted after 2027-02-21 09:05')
    expect(html).toContain('Your workspace still works')
    expect(html).toContain('data-testid="withdraw-deletion"')
    expect(html).not.toContain('data-testid="cannot-withdraw"')
    expect(html).not.toMatch(/can no longer be withdrawn|team will carry out/)
  })
  it('falls back to the window end date when a due request carries no hold end', async () => {
    const html = await render({ deletion: { ...confirmed, state: 'due', hold_until: null, can_withdraw: true } })
    expect(html).toContain('The deletion window ended on 2027-02-18')
    expect(html).toContain('data-testid="withdraw-deletion"')
  })
  it('says why a request cannot be withdrawn and offers no action once the deletion is running', async () => {
    const html = await render({ deletion: { ...confirmed, state: 'deleting', hold_until: '2027-02-21T09:05:00.000Z', can_withdraw: false } })
    expect(html).toContain('data-testid="deletion-running"')
    expect(html).toContain('Your workspace is being deleted')
    expect(html).toContain('data-testid="cannot-withdraw"')
    expect(html).toContain(messages['subscription.deletion.cannotWithdraw'])
    expect(html).not.toContain('<button')
    const stopped = await render({ deletion: { ...confirmed, state: 'due', hold_until: '2027-02-21T09:05:00.000Z', can_withdraw: false } })
    expect(stopped).toContain('data-testid="cannot-withdraw"')
    expect(stopped).not.toContain('data-testid="withdraw-deletion"')
  })
  it('disables every action until the page is interactive', async () => {
    const html = await render({ deletion: null, hydrated: false })
    expect(html).toMatch(/<button[^>]*disabled/)
  })
})

describe('deletion copy', () => {
  it('pins what outlives the deletion in both locales, with no period', () => {
    expect(locale('ar').snapshotCopy).toBe('عند تحديث النظام قد تُؤخذ نسخة كاملة مؤقتة من مساحة العمل وتبقى فترة بعد التحديث. إن حُذفت المساحة والنسخة قائمة، نحذف النسخة معها، ونرسل رسالة الاكتمال بعد أن نتحقق من زوالها.')
    expect(locale('en').snapshotCopy).toBe('When we update the system, a temporary full copy of the workspace may be made and kept for a while after the update. If the workspace is deleted while that copy exists, we delete the copy as well, and we send the completion mail after we have checked that the copy is gone.')
    expect(locale('ar').accountBackups).toBe('أما سجلات حسابك في نظامنا فقد تبقى في نسخه الاحتياطية الداخلية بعد إزالتها منه، إلى أن تنتهي صلاحية تلك النسخ وفق جدول الاحتفاظ لدينا، وقد تبقى كذلك في نسخة التحديث المؤقتة حتى التحديث التالي أو التنظيف. ونسخ سجلات الحساب هذه ليس فيها شيء من محتوى مساحة العمل.')
    expect(locale('en').accountBackups).toBe('Our system\'s internal backups may still hold your account records after we remove them from it, until those backups expire under our retention schedule; a temporary update copy may also hold them until the next update or clean-up. The copies of these account records hold none of your workspace content.')
    for (const lang of ['ar', 'en'] as const)
      for (const key of ['snapshotCopy', 'accountBackups']) expect(locale(lang)[key]).not.toMatch(/[0-9٠-٩]/)
  })
  it('does not say that all the data and backups are deleted', () => {
    for (const lang of ['ar', 'en'] as const) expect(locale(lang).deletes).not.toMatch(/\ball\b|جميع/i)
  })
  it('does not say that deleting the workspace removes everything', () => {
    for (const lang of ['ar', 'en'] as const) expect(locale(lang).intro).not.toMatch(/everything|كل ما/i)
  })
  it('keeps the same keys in Arabic and English and names every refusal the control plane answers', () => {
    const keys = (value: Record<string, unknown>, prefix = ''): string[] => Object.entries(value).flatMap(([k, v]) => typeof v === 'object' ? keys(v as Record<string, unknown>, `${prefix}${k}.`) : [`${prefix}${k}`])
    expect(keys(locale('ar')).sort()).toEqual(keys(locale('en')).sort())
    for (const code of ['invalid_code', 'company_name_mismatch', 'rate_limited', 'deletion_pending', 'deletion_in_progress', 'tenant_retired', 'tenant_retiring', 'no_workspace', 'no_manager_address']) {
      expect(deletionErrorKey(code)).toBe(`subscription.deletion.errors.${code}`)
      for (const lang of ['ar', 'en'] as const) expect(typeof (locale(lang).errors as Record<string, string>)[code]).toBe('string')
    }
    expect(deletionErrorKey('anything_else')).toBe('subscription.deletion.failed')
    expect(deletionErrorKey(null)).toBe('subscription.deletion.failed')
  })
  it('points to the data export only when the user can use it', async () => {
    const withLink = await render({ deletion: null, canExport: true })
    expect(withLink).toContain('data-testid="export-first"')
    expect(withLink).toContain('/settings/system/export')
    expect(await render({ deletion: null })).not.toContain('data-testid="export-first"')
    expect(await render({ deletion: requested, canExport: true })).toContain('data-testid="export-first"')
    expect(await render({ deletion: confirmed, canExport: true })).not.toContain('data-testid="export-first"')
  })
})
