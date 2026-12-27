import { describe, expect, it, vi } from 'vitest'
import type { AppSearchApi } from '../../types'
import { projectsSearch } from '../search'
import { fetchProjectOptions } from '../projectOptions'

const refs = (start: number, count: number) => Array.from({ length: count }, (_, i) => ({ id: start + i, name: `Project ${start + i}` }))

describe('project global search', () => {
  it('sends the term and offset to the minimal endpoint, including records beyond 200 and 1000', async () => {
    const api = vi.fn(async (_url: string, options: { query?: Record<string, unknown> }) => refs(Number(options.query?.offset) + 1, 21)) as unknown as AppSearchApi
    expect(projectsSearch.serverSearch).toBe(true)
    expect(projectsSearch.queryKey('إدارة')).toEqual(['search', 'projects', 'إدارة'])
    const page = await projectsSearch.search(api, 'اداره', 1000)
    expect(api).toHaveBeenCalledWith('/api/v1/projects', expect.objectContaining({
      query: { minimal: 1, q: 'اداره', limit: 21, offset: 1000, sort: 'name' },
    }))
    expect(page.rows).toHaveLength(20)
    expect(page.rows[0]).toEqual({ id: 1001, label: 'Project 1001', to: '/projects/1001' })
    expect(page.nextOffset).toBe(1020)
    expect(page.total).toBeUndefined()
    expect(page.truncated).toBeUndefined()
  })

  it('forwards explicit cancellation and never masks an aborted request as empty', async () => {
    const controller = new AbortController()
    const api = vi.fn(async (_url: string, options: { signal?: AbortSignal }) => {
      expect(options.signal).toBe(controller.signal)
      throw new DOMException('Aborted', 'AbortError')
    }) as unknown as AppSearchApi
    controller.abort()
    await expect(fetchProjectOptions(api, 'اداره', 0, controller.signal)).rejects.toMatchObject({ name: 'AbortError' })
  })

  it('keeps row 201 reachable and stops only after the extra result is absent', async () => {
    const api = vi.fn(async () => refs(201, 1)) as unknown as AppSearchApi
    const page = await projectsSearch.search(api, 'Project 201', 200)
    expect(page.rows.map(row => row.id)).toEqual([201])
    expect(page.nextOffset).toBeUndefined()
    expect(projectsSearch.truncatedKey).toBeUndefined()
    const empty = await projectsSearch.search(vi.fn(async () => []) as unknown as AppSearchApi, 'missing', 0)
    expect(empty.rows).toEqual([])
    expect(empty.nextOffset).toBeUndefined()
  })
})
