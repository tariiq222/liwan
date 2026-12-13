import { TelephonyLineListSchema, type TelephonyBusinessHours, type TelephonyIvrConfig } from '@liwan/contracts'
import lineList from '../../../../packages/contracts/fixtures/telephony/line-list.json'
export const ivrLines = TelephonyLineListSchema.parse(lineList).items.map(line => ({ ...line, numbers: line.numbers.map(number => ({ ...number, followBusinessHours: true })) }))
export const ivrPrompts = [{ id: 4, name: 'الترحيب', durationMs: 18000 }, { id: 7, name: 'خارج الدوام', durationMs: 9000 }]
export const ivrHours: TelephonyBusinessHours = { timezone: 'Asia/Riyadh', weekly: [{ day: 0, startMinute: 540, endMinute: 1020 }], exceptions: [{ date: '2026-12-25', windows: [] }], closedDestination: { type: 'hangup', extension: null, queue: null, announcement: null, number: null } }
export const ivrConfig: TelephonyIvrConfig = { menus: [{ key: 'main', name: 'خدمة العملاء', promptId: 4, timeoutSeconds: 5, attempts: 2, options: [{ digit: '1', destination: { type: 'queue', queueId: 8 } }, { digit: '2', destination: { type: 'extension', extensionId: 9 } }], fallback: { type: 'hangup' } }], bindings: ivrLines.flatMap(line => line.numbers.map(number => ({ lineId: line.id, number: number.number, menuKey: 'main' }))), closedPromptId: 7 }
/** Five levels, including a single-choice inner menu and a shared accounts destination. */
export const ivrNestedConfig: TelephonyIvrConfig = {
  ...ivrConfig,
  menus: [
    { ...ivrConfig.menus[0]!, name: 'الترحيب الرئيسي', options: [{ digit: '1', destination: { type: 'menu', menuKey: 'sales' } }, { digit: '2', destination: { type: 'menu', menuKey: 'accounts' } }] },
    { ...ivrConfig.menus[0]!, key: 'sales', name: 'المبيعات وخدمة العملاء', options: [{ digit: '1', destination: { type: 'menu', menuKey: 'existing' } }, { digit: '2', destination: { type: 'menu', menuKey: 'accounts' } }] },
    { ...ivrConfig.menus[0]!, key: 'existing', name: 'متابعة طلب قائم', options: [{ digit: '1', destination: { type: 'menu', menuKey: 'tracking' } }] },
    { ...ivrConfig.menus[0]!, key: 'tracking', name: 'متابعة حالة الطلب والتوصيل', options: [{ digit: '1', destination: { type: 'menu', menuKey: 'accounts' } }] },
    { ...ivrConfig.menus[0]!, key: 'accounts', name: 'الفواتير والحسابات', options: [{ digit: '1', destination: { type: 'queue', queueId: 8 } }, { digit: '2', destination: { type: 'extension', extensionId: 9 } }] },
  ],
}
