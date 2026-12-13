import { z } from 'zod'
import { TelephonyIdSchema, TelephonyNumberSchema } from './shared'
const NameSchema = z.string().trim().min(1).max(80)
const KeySchema = z.string().regex(/^[a-zA-Z0-9_-]{1,48}$/)
const RevisionSchema = z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER)
const TerminalDestinationSchema = z.discriminatedUnion('type', [
  z.strictObject({ type: z.literal('queue'), queueId: TelephonyIdSchema }),
  z.strictObject({ type: z.literal('extension'), extensionId: TelephonyIdSchema }),
])
export const TelephonyIvrDestinationSchema = z.union([TerminalDestinationSchema, z.strictObject({ type: z.literal('menu'), menuKey: KeySchema })])
export const TelephonyIvrFallbackSchema = z.union([TerminalDestinationSchema, z.strictObject({ type: z.literal('hangup') })])
export const TelephonyIvrOptionSchema = z.strictObject({ digit: z.string().regex(/^[0-9]$/), destination: TelephonyIvrDestinationSchema })
export const TelephonyIvrMenuSchema = z.strictObject({
  key: KeySchema, name: NameSchema, promptId: TelephonyIdSchema,
  timeoutSeconds: z.number().int().min(2).max(30), attempts: z.number().int().min(1).max(3),
  options: z.array(TelephonyIvrOptionSchema).min(1).max(10).refine(items => new Set(items.map(item => item.digit)).size === items.length, 'digits must be unique'),
  fallback: TelephonyIvrFallbackSchema,
})
function validateMenuGraph(menus: z.infer<typeof TelephonyIvrMenuSchema>[], context: z.RefinementCtx) {
  const byKey = new Map(menus.map(menu => [menu.key, menu]))
  const visiting = new Set<string>()
  const depths = new Map<string, number>()
  const depth = (key: string): number => {
    if (visiting.has(key)) throw new Error('menu destinations must not contain cycles')
    const menu = byKey.get(key)
    if (!menu) throw new Error('menu destinations must reference a menu in this configuration')
    const cached = depths.get(key)
    if (cached !== undefined) return cached
    visiting.add(key)
    let longest = 1
    for (const option of menu.options) {
      if (option.destination.type === 'menu') longest = Math.max(longest, 1 + depth(option.destination.menuKey))
    }
    visiting.delete(key)
    if (longest > 5) throw new Error('menu paths may contain at most five menus')
    depths.set(key, longest)
    return longest
  }
  try { for (const menu of menus) depth(menu.key) }
  catch (error) { context.addIssue({ code: 'custom', path: ['menus'], message: (error as Error).message }) }
}
export const TelephonyIvrBindingSchema = z.strictObject({ lineId: TelephonyIdSchema, number: TelephonyNumberSchema, menuKey: KeySchema })
export const TelephonyIvrConfigSchema = z.strictObject({
  menus: z.array(TelephonyIvrMenuSchema).max(32), bindings: z.array(TelephonyIvrBindingSchema).max(1000), closedPromptId: TelephonyIdSchema.nullable(),
}).refine(value => new Set(value.menus.map(menu => menu.key)).size === value.menus.length, 'menu keys must be unique')
  .refine(value => new Set(value.bindings.map(binding => `${binding.lineId}:${binding.number}`)).size === value.bindings.length, 'bindings must be unique')
  .refine(value => value.bindings.every(binding => value.menus.some(menu => menu.key === binding.menuKey)), 'bindings must reference a menu')
  .superRefine((value, context) => validateMenuGraph(value.menus, context))
  .refine(value => new Set([...value.menus.map(menu => menu.promptId), ...(value.closedPromptId ? [value.closedPromptId] : [])]).size <= 8, 'at most eight distinct prompts')
export const TelephonyIvrSchema = z.strictObject({ revision: RevisionSchema, draft: TelephonyIvrConfigSchema, active: TelephonyIvrConfigSchema, pending: z.boolean() })
export const TelephonyIvrWriteSchema = z.strictObject({ revision: RevisionSchema, draft: TelephonyIvrConfigSchema })
export const TelephonyIvrActivateSchema = z.strictObject({ revision: RevisionSchema })
export const TelephonyPromptSchema = z.strictObject({ id: TelephonyIdSchema, name: NameSchema, durationMs: z.number().int().min(1).max(120000) })
export const TelephonyPromptListSchema = z.strictObject({ items: z.array(TelephonyPromptSchema), total: z.number().int().nonnegative() })
export const TelephonyPromptUploadSchema = z.strictObject({ name: NameSchema, filename: z.string().min(1).max(255).regex(/\.(wav|mp3)$/i), contentBase64: z.string().min(4).max(6990508) })
export const TelephonyPromptPreviewSchema = z.strictObject({ contentBase64: z.string().min(4) })
export const TelephonyPromptDeleteSchema = z.strictObject({ deleted: z.literal(true), id: TelephonyIdSchema })
export type TelephonyIvrDestination = z.infer<typeof TelephonyIvrDestinationSchema>
export type TelephonyIvrFallback = z.infer<typeof TelephonyIvrFallbackSchema>
export type TelephonyIvrOption = z.infer<typeof TelephonyIvrOptionSchema>
export type TelephonyIvrMenu = z.infer<typeof TelephonyIvrMenuSchema>
export type TelephonyIvrBinding = z.infer<typeof TelephonyIvrBindingSchema>
export type TelephonyIvrConfig = z.infer<typeof TelephonyIvrConfigSchema>
export type TelephonyIvr = z.infer<typeof TelephonyIvrSchema>
export type TelephonyIvrWrite = z.infer<typeof TelephonyIvrWriteSchema>
export type TelephonyIvrActivate = z.infer<typeof TelephonyIvrActivateSchema>
export type TelephonyPrompt = z.infer<typeof TelephonyPromptSchema>
export type TelephonyPromptList = z.infer<typeof TelephonyPromptListSchema>
export type TelephonyPromptUpload = z.infer<typeof TelephonyPromptUploadSchema>
export type TelephonyPromptPreview = z.infer<typeof TelephonyPromptPreviewSchema>
export type TelephonyPromptDelete = z.infer<typeof TelephonyPromptDeleteSchema>
