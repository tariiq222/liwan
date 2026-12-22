import { actorGrant } from './actor-grant.js'
import { actorRevoke } from './actor-revoke.js'
import type { CliCommand } from './args.js'
import { deletionWithdraw } from './deletion-withdraw.js'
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
  'actor-grant': actorGrant,
  'actor-revoke': actorRevoke,
  'deletion-withdraw': deletionWithdraw,
}
