import { describe, expect, it, vi } from 'vitest'
import { sendDemoCode } from '../mail.js'
import { fakeMail } from './support-surface.js'

describe('demo code mail', () => {
  const input = { to: 'sara@company.example.com', deliveryId: '00000000-0000-4000-8000-000000000001', code: '042917' }

  it('puts the code first in the subject and says both languages and its lifetime', async () => {
    const mail = fakeMail()
    expect(await sendDemoCode(mail.adapter, input)).toBe(true)
    const [sent] = mail.sent
    expect(sent).toMatchObject({ to: input.to, message_id: `demo-${input.deliveryId}@liwan` })
    expect(sent!.subject.startsWith('042917 | ')).toBe(true)
    expect(sent!.subject).toContain('رمز تجربة نظام ليوان | Your LiwanOS demo code')
    for (const line of ['042917', 'أدخل هذا الرمز في صفحة التجربة', 'الرمز صالح 10 دقائق', 'The code is valid for 10 minutes', 'Ignore this message if you did not ask for it']) expect(sent!.text).toContain(line)
    expect(sent!.html).toContain('تجربة النظام')
  })

  it('says between the instruction and the code how long the workspace lasts', async () => {
    const mail = fakeMail()
    await sendDemoCode(mail.adapter, input)
    for (const body of [mail.sent[0]!.text, mail.sent[0]!.html!]) {
      const places = ['Enter this code on the demo page', 'ستحصل على مساحة تجربة خاصة بك لمدة 24 ساعة.', 'You will get your own private trial workspace for 24 hours.', input.code].map(line => body.indexOf(line))
      expect(places).not.toContain(-1)
      expect(places).toEqual([...places].sort((a, b) => a - b))
    }
  })

  it('reports a refused send without the address the server quoted', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    const mail = fakeMail()
    mail.failing = true
    expect(await sendDemoCode(mail.adapter, input)).toBe(false)
    expect(JSON.stringify(log.mock.calls)).not.toContain(input.to)
    expect(log).toHaveBeenCalledOnce()
    log.mockRestore()
  })

  it('counts a message the server did not accept as not sent', async () => {
    expect(await sendDemoCode({ send: async () => ({ accepted: false, provider_message_id: '' }) }, input)).toBe(false)
  })
})
