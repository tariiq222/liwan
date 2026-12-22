import { z, type ZodType } from 'zod'

export const PLATFORM_READ_PAGE_SIZE = 25
export const PLATFORM_READ_MAX_PAGE = 10_000

/** The input of every list route. */
export const platformPageInputSchema = z.strictObject({ page: z.int().min(1).max(PLATFORM_READ_MAX_PAGE).default(1) })
export type PlatformPageInput = z.infer<typeof platformPageInputSchema>

/** `{items, total}` with the page asked for and the fixed page size. */
export function platformListSchema<T extends ZodType>(item: T) {
  return z.strictObject({ items: z.array(item).max(PLATFORM_READ_PAGE_SIZE), total: z.int().nonnegative(), page: z.int().min(1), page_size: z.literal(PLATFORM_READ_PAGE_SIZE) })
}

export const platformInstantSchema = z.iso.datetime()
