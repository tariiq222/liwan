import { z } from 'zod'
import { catalogReleaseSchema } from './commercial/schemas.js'

export const catalogReleaseViewSchema = catalogReleaseSchema.extend({ created_at: z.string() })
export const catalogReleaseCreateSchema = z.strictObject({ catalog_version: z.string().min(1).max(100), reason: z.string().trim().min(3).max(1000) })

export type CatalogReleaseView = z.infer<typeof catalogReleaseViewSchema>
