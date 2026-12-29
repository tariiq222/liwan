import { z } from 'zod'

/** A starting set of modules an application offers; `features` are keys of its own modules. */
export const FeaturePresetSchema = z.object({
  id: z.string(),
  label_ar: z.string(),
  label_en: z.string(),
  features: z.array(z.string()),
}).strict()
export type FeaturePreset = z.infer<typeof FeaturePresetSchema>

/** One registry feature; `parent` is the application root of a module, and labels and switch-off warnings are null where none is declared. */
export const PlatformFeatureSchema = z.object({
  key: z.string(),
  type: z.enum(['boolean', 'limit']),
  owner: z.string(),
  parent: z.string().nullable(),
  requires: z.array(z.string()),
  label_ar: z.string().nullable(),
  label_en: z.string().nullable(),
  off_warning_ar: z.string().nullable(),
  off_warning_en: z.string().nullable(),
  presets: z.array(FeaturePresetSchema),
}).strict()
export type PlatformFeature = z.infer<typeof PlatformFeatureSchema>

/** `GET /api/v1/platform/features`: the whole registry in definition order. */
export const PlatformFeatureListSchema = z.object({
  items: z.array(PlatformFeatureSchema),
  total: z.number().int().min(0),
}).strict()
export type PlatformFeatureList = z.infer<typeof PlatformFeatureListSchema>
