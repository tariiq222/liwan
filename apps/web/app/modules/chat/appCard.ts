import type { AppCard } from '../types'
import { chatCount } from './summary'

/** Conversations with unread messages, and the channels the person belongs to. */
export const chatAppCard: AppCard = {
  category: 'team',
  plan: 'included',
  surface: 'lav',
  figures: [
    { labelKey: 'launcher.figures.chat.unread', ...chatCount('unread') },
    { labelKey: 'launcher.figures.chat.channels', ...chatCount('channels') },
  ],
}
