import type { CliCommand } from './args.js'
import { operationCancel } from './operation-cancel.js'
import { operationRetry } from './operation-retry.js'
import { resume } from './resume.js'
import { suspend } from './suspend.js'

/** The break-glass commands of `admin.ts`, by the name typed after `admin --`. */
export const commands: Record<string, CliCommand> = {
  suspend,
  resume,
  'operation-retry': operationRetry,
  'operation-cancel': operationCancel,
}
