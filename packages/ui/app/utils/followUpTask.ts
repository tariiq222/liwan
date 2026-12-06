/** A row of the follow-up tasks card: what the tasks application lists, as the card reads it. */
export interface FollowUpTask {
  id: number
  name: string
  state: 'open' | 'done' | 'cancelled'
  priority: 'normal' | 'high'
  date_deadline: string | null
  assignees: readonly { name: string }[]
  href: string
}

/** The message an application shows once the task its card emitted is saved. */
export const FOLLOW_UP_TASK_ADDED = 'followUpTasks.added'

/** What the card's form emits: a name and a deadline, and the optional fields the user filled. */
export interface FollowUpTaskDraft {
  name: string
  date_deadline: string
  priority: 'normal' | 'high'
  description?: string
  assignees?: number[]
}
