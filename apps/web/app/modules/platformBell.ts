import type { AppBellKind } from './types'
import { SUBSCRIPTION_CAPABILITY } from '../utils/customerCapabilities'
import { TENANT_EXPORT_PAGE } from '../utils/tenantExport'

/**
 * Bell kinds of the platform itself, which belongs to no application manifest (the customer subscription
 * is foundation, not an application). `storage.limit_warning` and `tenant.export_result` go to the tenant administrators, the same
 * holders as `subscription.manage` (see `deriveCustomerCapabilities`); the server words the title and body.
 */
export const PLATFORM_BELL: { capabilities: readonly string[]; kinds: readonly AppBellKind[] } = {
  capabilities: [SUBSCRIPTION_CAPABILITY, 'access.users.assign_roles', 'tenant.export'],
  kinds: [
    { kind: 'storage.limit_warning', href: () => '/subscription/change' },
    // The requester of a tenant data export gets this when the file is ready or the build failed; the server words it.
    { kind: 'tenant.export_result', href: () => TENANT_EXPORT_PAGE },
    // The system administrators hear what the vendor support account did; the access log holds the detail.
    { kind: 'support.approval_settings_changed', href: () => '/settings/team/access-log' },
    { kind: 'employee.archived_access_kept', href: () => '/settings/team/access-log' },
    // An upgrade took that account off work nobody can take over: they give somebody the role.
    { kind: 'support.work_unowned', href: () => '/settings/team' },
  ],
}
