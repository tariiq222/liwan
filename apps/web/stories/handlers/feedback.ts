import { http, HttpResponse } from 'msw'

/** The product's feedback desk in a story: `GET /api/feedback/config`, then the answer or the refusal of `POST /api/feedback`. */
export const feedbackConfig = (configured: boolean) => http.get('/api/feedback/config', () => HttpResponse.json({ configured }))

export const feedbackAccepted = http.post('/api/feedback', () => HttpResponse.json({
  ticket_number: 'TCK-00418',
  follow_up_url: 'https://support.example.com/tickets/TCK-00418',
  next_step: 'استلم فريق المنتج طلبك وسيرد عليك خلال يوم عمل.',
}))

export const feedbackRefused = (status: number, code: string) => http.post('/api/feedback', () => HttpResponse.json({ statusCode: status, data: { code } }, { status }))

/** What the shell shows when the desk exists: the user menu row to the form. */
export const feedbackHandlers = [feedbackConfig(true), feedbackAccepted]
