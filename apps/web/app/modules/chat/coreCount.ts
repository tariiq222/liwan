import { chatCount } from './summary'
import type { AppCoreCount } from '../types'

/** The badge of «المحادثات» in the core-app row and the phone tab bar: the conversations with something unread. */
export const chatCoreCount: AppCoreCount = {
  id: 'chat',
  capability: 'liwan.internal',
  to: '/chat',
  ...chatCount('unread'),
}
