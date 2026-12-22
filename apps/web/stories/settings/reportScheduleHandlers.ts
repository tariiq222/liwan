import { http, HttpResponse, delay } from 'msw'
import { MeSchema, type TelephonyReportSchedule, type TelephonyReportScheduleWrite } from '@liwan/contracts'
import { me } from '../fixtures/pmo'
import { telephonyQueues } from './telephonyHandlers'

export const reportSchedule: TelephonyReportSchedule = { id: 5, name: 'تقرير خدمة العملاء', frequency: 'weekly', time: '08:00', timezone: 'Asia/Riyadh', queue: { id: 8, name: 'خدمة العملاء' }, recipients: [{ id: 7, name: 'نورة العتيبي' }], active: true, nextRunAt: '2026-12-14T05:00:00Z', lastRunAt: '2026-12-07T05:00:00Z', lastStatus: 'queued' }
const written = (body: TelephonyReportScheduleWrite): TelephonyReportSchedule => ({ ...reportSchedule, name: body.name, frequency: body.frequency, time: body.time, timezone: body.timezone, active: body.active, queue: telephonyQueues.find(queue => queue.id === body.queueId) ? { id: body.queueId!, name: telephonyQueues.find(queue => queue.id === body.queueId)!.name } : null, recipients: reportSchedule.recipients.filter(person => body.recipientIds.includes(person.id)) })
export function reportScheduleHandlers(scenario: { items?: TelephonyReportSchedule[]; failure?: boolean; forbidden?: boolean; loading?: boolean; recipientFailure?: boolean } = {}) {
  const read = (body: object, failure = scenario.failure) => async () => {
    if (scenario.loading) await delay('infinite')
    return failure ? HttpResponse.json({ code: 'server_error', message: 'تعذّر تحميل التقارير المجدولة' }, { status: 500 }) : HttpResponse.json(body as Record<string, unknown>)
  }
  const features = ['telephony.enabled', 'telephony.queues']
  const identity = MeSchema.parse({ ...me, capabilities: scenario.forbidden ? ['telephony.use'] : ['telephony.use', 'telephony.supervise'], platform: { schema_version: 1, policy_revision: 1, is_demo: false, demo_expires_at: null, state: 'active', valid_until: null, read_only: false, readable_features: features, writable_features: features } })
  return { msw: { handlers: { api: [
    http.get('/api/v1/me', () => HttpResponse.json(identity)),
    http.get('/api/v1/telephony/queues', read({ items: telephonyQueues, total: telephonyQueues.length })),
    http.get('/api/v1/telephony/report-schedules/recipients', ({ request }) => {
      if (scenario.recipientFailure) return HttpResponse.json({ code: 'server_error', message: 'تعذّر تحميل المستلمين' }, { status: 500 })
      const q = new URL(request.url).searchParams.get('q') ?? ''
      const items = reportSchedule.recipients.filter(person => person.name.includes(q))
      return HttpResponse.json({ items, total: items.length })
    }),
    http.get('/api/v1/telephony/report-schedules', read({ items: scenario.items ?? [reportSchedule], total: (scenario.items ?? [reportSchedule]).length })),
    http.post('/api/v1/telephony/report-schedules', async ({ request }) => HttpResponse.json(written(await request.json() as TelephonyReportScheduleWrite))),
    http.patch('/api/v1/telephony/report-schedules/:id', async ({ request }) => HttpResponse.json(written(await request.json() as TelephonyReportScheduleWrite))),
  ] } } }
}
