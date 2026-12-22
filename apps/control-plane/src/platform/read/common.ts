import type { z, ZodType } from 'zod'
import { PLATFORM_READ_PAGE_SIZE } from '@liwan/commercial-contracts/platform/read'

export const pageOffset = (page: number) => (page - 1) * PLATFORM_READ_PAGE_SIZE

/** Builds the list answer and validates it against the route's list schema. */
export function listAnswer<S extends ZodType>(schema: S, page: number, items: unknown[], total: number): { status: 200; data: z.infer<S> } {
  return { status: 200, data: schema.parse({ items, total, page, page_size: PLATFORM_READ_PAGE_SIZE }) }
}

/** Validates one record answer against its schema. */
export function recordAnswer<S extends ZodType>(schema: S, value: unknown): { status: 200; data: z.infer<S> } {
  return { status: 200, data: schema.parse(value) }
}

export const uuidPath = '([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})'

/** An instant as the contracts carry it. */
export const instantOf = (value: Date): string => value.toISOString()
export const instantOrNull = (value: Date | null): string | null => (value ? instantOf(value) : null)
