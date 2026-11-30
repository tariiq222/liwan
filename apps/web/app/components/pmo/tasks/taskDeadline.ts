import type { Task } from '@liwan/contracts'
import { deadlineLabel, deadlineTag } from '../../../composables/taskState'
import { formatDate } from '@liwan/ui/app/utils/formatDate'

// Calendar days from today to the deadline, both read in the viewer's local zone - the same zone the
// Deadline property prints its date in. The server's `days_remaining` counts UTC dates, so around
// midnight (or on a stale cached row) it can disagree with the date shown beside it; whenever a
// deadline exists this is derived from it instead, and the server value is only the fallback.
export function taskDaysRemaining(task: Pick<Task, 'date_deadline' | 'days_remaining'>, now: Date = new Date()): number | null {
  if (!task.date_deadline) return task.days_remaining
  const deadline = new Date(task.date_deadline)
  if (Number.isNaN(deadline.getTime())) return task.days_remaining
  const deadlineDay = Date.UTC(deadline.getFullYear(), deadline.getMonth(), deadline.getDate())
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())
  return Math.round((deadlineDay - today) / 86_400_000)
}

/**
 * The deadline the API stores for a picked local day: that day's wall clock in the viewer's zone at `time`
 * (23:59, the last minute of the day, unless the caller names another), converted to an instant. Writing the
 * picked day as a literal UTC wall clock (`${day}T23:59:00Z`) saves an instant one offset away, so a UTC+3
 * viewer's "1 March" comes back as 29 February or 2 March.
 *
 * Second precision: toISOString() emits milliseconds and the API's `iso` shape has none.
 */
export function deadlineFromDay(day: string, time = '23:59'): string {
  const [year = 0, month = 1, date = 1] = day.split('-').map(Number)
  const [hours = 0, minutes = 0] = time.split(':').map(Number)
  const local = new Date(
    Number.isFinite(year) ? year : 0,
    (Number.isFinite(month) ? month : 1) - 1,
    Number.isFinite(date) ? date : 1,
    Number.isFinite(hours) ? hours : 0,
    Number.isFinite(minutes) ? minutes : 0,
    0, 0,
  )
  return `${local.toISOString().slice(0, 19)}Z`
}

/**
 * The deadline sent for a task in a project with planning enabled: an instant whose UTC date is the picked day, because
 * the server checks the milestone and schedule bounds on the UTC date of `date_deadline`. East of UTC the local last
 * minute already lands on that date; west of it that instant is the next UTC day, so 23:59 UTC of the picked day is
 * sent instead. Sent without a `planned_start`, the instant is stored as it is. Sent with one, the server stores the
 * UTC date alone (midnight), so west of UTC the stored deadline then reads as the previous local day.
 */
export function scheduledDeadlineFromDay(day: string): string {
  const localEnd = deadlineFromDay(day)
  return localEnd.slice(0, 10) === day ? localEnd : `${day}T23:59:00Z`
}

/** The deadline tag of a task (tone, icon, label and the full date as tooltip), or null without a deadline (no tag is drawn). */
export function deadlineTagView(task: Pick<Task, 'date_deadline' | 'days_remaining' | 'is_closed'>, t: Parameters<typeof deadlineLabel>[1]) {
  const days = taskDaysRemaining(task)
  const tag = deadlineTag(days, task.is_closed)
  if (!tag) return null
  const date = task.date_deadline ? formatDate(task.date_deadline) : undefined
  return { ...tag, label: task.is_closed && date ? date : deadlineLabel(days, t), title: date }
}

/** A task due within this many days (or overdue) is coloured in the table. */
export const DEADLINE_SOON_DAYS = 3

/**
 * The deadline cell of the table: the plain date, coloured only when an unfinished task is overdue (`overdue`) or due
 * within three days (`soon`); a finished task and a far deadline stay plain. Null without a deadline (the cell shows a dash).
 */
export function deadlineCellView(task: Pick<Task, 'date_deadline' | 'days_remaining' | 'is_closed'>, now: Date = new Date()) {
  const days = taskDaysRemaining(task, now)
  if (days === null) return null
  const date = formatDate(task.date_deadline)
  if (!date) return null
  const tone = task.is_closed ? null : days < 0 ? 'overdue' as const : days <= DEADLINE_SOON_DAYS ? 'soon' as const : null
  return { text: date, tone }
}
