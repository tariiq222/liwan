import { isAbsolute } from 'node:path'

/** The operator paths a read route needs beyond the database; a platform handler receives only its pool and input, so they are read from the environment. */
export type ReadSources = { backupReportDir?: string; tenantRegistryPath?: string; billingSourceMappingPath?: string }

/** The same variables and the same refusal of a relative path as `loadConfig`. */
export function readSourcesFromEnv(env: NodeJS.ProcessEnv = process.env): ReadSources {
  const sources: ReadSources = { backupReportDir: env.LIWAN_BACKUP_REPORT_DIR || undefined, tenantRegistryPath: env.LIWAN_TENANT_REGISTRY_PATH || undefined, billingSourceMappingPath: env.LIWAN_BILLING_SOURCE_MAPPING || undefined }
  for (const path of Object.values(sources)) if (path && !isAbsolute(path)) throw new Error('operator paths must be absolute')
  return sources
}
