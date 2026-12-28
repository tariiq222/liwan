import { actorGrant } from './actor-grant.js'
import { actorRevoke } from './actor-revoke.js'
import { actorRevokeAll } from './actor-revoke-all.js'
import type { CliCommand } from './args.js'
import { billingSourceActivate } from './billing-source-activate.js'
import { billingSourceAdopt } from './billing-source-adopt.js'
import { billingSourceDeactivate } from './billing-source-deactivate.js'
import { billingSourceFounding } from './billing-source-founding.js'
import { deletionWithdraw } from './deletion-withdraw.js'
import { entitlementReconfigureRetry } from './entitlement-reconfigure-retry.js'
import { entitlementGrant } from './entitlement-grant.js'
import { operationCancel } from './operation-cancel.js'
import { operationRetry } from './operation-retry.js'
import { resume } from './resume.js'
import { suspend } from './suspend.js'
import { tenantAdopt } from './tenant-adopt.js'
import { tenantExport } from './tenant-export.js'
import { tenantHosting } from './tenant-hosting.js'
import { workspaceMaintenance } from './workspace-maintenance.js'

/** The break-glass commands of `admin.ts`, by the name typed after `admin --`. */
export const commands: Record<string, CliCommand> = {
  suspend,
  resume,
  'operation-retry': operationRetry,
  'operation-cancel': operationCancel,
  'actor-grant': actorGrant,
  'actor-revoke': actorRevoke,
  'actor-revoke-all': actorRevokeAll,
  'deletion-withdraw': deletionWithdraw,
  'billing-source-adopt': billingSourceAdopt,
  'billing-source-activate': billingSourceActivate,
  'billing-source-deactivate': billingSourceDeactivate,
  'billing-source-founding': billingSourceFounding,
  'entitlement-grant': entitlementGrant,
  'entitlement-reconfigure-retry': entitlementReconfigureRetry,
  'tenant-export': tenantExport,
  'tenant-adopt': tenantAdopt,
  'tenant-hosting': tenantHosting,
  'workspace-maintenance': workspaceMaintenance,
}
