import { ProjectRefSchema } from '@liwan/contracts'
import type { z } from 'zod'
import type { AppSearchApi } from '../types'

type ProjectRef = z.infer<typeof ProjectRefSchema>

export const PROJECT_OPTIONS_PAGE = 20

/** Minimal arrays have no total: one extra result proves that another page exists. */
export async function fetchProjectOptions(api: AppSearchApi, q: string, offset: number, signal?: AbortSignal): Promise<{ items: ProjectRef[]; hasMore: boolean }> {
  const projects = await api('/api/v1/projects', {
    query: { minimal: 1, q, limit: PROJECT_OPTIONS_PAGE + 1, offset, sort: 'name' },
    schema: ProjectRefSchema.array(),
    signal,
  })
  return { items: projects.slice(0, PROJECT_OPTIONS_PAGE), hasMore: projects.length > PROJECT_OPTIONS_PAGE }
}
