import type { MailAdapter } from '../commercial/mail-adapter.js'
import { sendMail, type MailContent } from '../commercial/mail-layout.js'
import { logCode } from '../log-text.js'
import { CODE_TTL_MINUTES, SESSION_HOURS } from './settings.js'

/** The upper bound of one code mail, connect to QUIT: a visitor is waiting for the answer. */
export const DEMO_MAIL_TIMEOUT_MS = 10_000

function demoCodeMail(code: string): MailContent {
  return {
    title: { ar: 'رمز تجربة نظام ليوان', en: 'Your LiwanOS demo code' },
    tag: { ar: 'تجربة النظام', en: 'Demo' },
    subjectPrefix: code,
    blocks: [
      { type: 'p', ar: 'أدخل هذا الرمز في صفحة التجربة لتبدأ.', en: 'Enter this code on the demo page to start.' },
      { type: 'p', ar: `ستحصل على مساحة تجربة خاصة بك لمدة ${SESSION_HOURS} ساعة.`, en: `You will get your own private trial workspace for ${SESSION_HOURS} hours.` },
      { type: 'code', code },
      { type: 'note', ar: `الرمز صالح ${CODE_TTL_MINUTES} دقائق. إن لم تطلبه فتجاهل هذه الرسالة.`, en: `The code is valid for ${CODE_TTL_MINUTES} minutes. Ignore this message if you did not ask for it.` },
    ],
  }
}

/** True when the mail server accepted the message. A refusal is not reported further: its text can quote the recipient. */
export async function sendDemoCode(mail: MailAdapter, input: { to: string; deliveryId: string; code: string }): Promise<boolean> {
  try {
    const result = await sendMail(mail, { to: input.to, message_id: `demo-${input.deliveryId}@liwan`, content: demoCodeMail(input.code) })
    return result.accepted
  } catch (error) {
    console.error('[control-plane] demo code mail failed: %s', logCode(error))
    return false
  }
}
