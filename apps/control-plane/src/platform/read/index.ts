import type { PlatformRoute } from '../routes.js'
import { ATTENTION_ROUTES } from './attention.js'
import { AUDIT_ROUTES } from './audit.js'
import { BACKUP_ROUTES } from './backups.js'
import { DEMOS_ROUTES } from './demos.js'
import { HEALTH_ROUTES } from './health.js'
import { OPERATIONS_ROUTES } from './operations.js'
import { RELEASE_ROUTES } from './releases.js'
import { SUBSCRIPTION_ROUTES } from './subscriptions.js'
import { WORKSPACES_ROUTES } from './workspaces.js'

/** Every read-only route of the platform API; none changes state. */
export const READ_ROUTES: readonly PlatformRoute[] = [
  ...WORKSPACES_ROUTES, ...DEMOS_ROUTES, ...OPERATIONS_ROUTES, ...BACKUP_ROUTES, ...HEALTH_ROUTES, ...RELEASE_ROUTES, ...AUDIT_ROUTES, ...SUBSCRIPTION_ROUTES, ...ATTENTION_ROUTES,
]
