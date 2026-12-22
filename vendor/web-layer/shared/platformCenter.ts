import { z } from 'zod'
import { tenantDeletionRequestSchema } from '@liwan/commercial-contracts'

/** Where the browser reaches the centre; every route is below it (see README.md). */
export const PLATFORM_CENTER_API = '/api/platform-center'

/** What withdrawing a customer's deletion request answers: the request as it stands now. */
export const platformDeletionWithdrawResultSchema = z.object({ deletion: tenantDeletionRequestSchema.nullable() })
export type PlatformDeletionWithdrawResult = z.infer<typeof platformDeletionWithdrawResultSchema>
