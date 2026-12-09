import { readFileSync } from 'node:fs'
import ts from 'typescript'
import { computed, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { RECENT_RECORDS_COOKIE_PREFIX, recentRecordsOwner, rememberRecentRecord, savedRecentRecords, type RecentRecordsCookie } from '../nav/recentRecords'
import { RECENT_RECORDS_MAX_AGE, useRecentRecords } from '../useRecentRecords'

const originalTenancyMode = process.env.LIWAN_TENANCY_MODE

const ssrSource = readFileSync(new URL('../useRecentRecords.ts', import.meta.url), 'utf8')
  .replace(/^import .*\n/gm, '')
  .replaceAll('import.meta.server', 'true')
const ssrJs = ts.transpileModule(ssrSource, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText

function setup(options: { protocol?: string; initialCookie?: RecentRecordsCookie | null; me?: { id: number; company: { id: number } } | null } = {}) {
  const cookieRef = ref<RecentRecordsCookie | null>(options.initialCookie ?? null)
  const useCookie = vi.fn(() => cookieRef)
  const states = new Map<string, ReturnType<typeof ref>>()
  const useState = vi.fn((key: string, init: () => unknown) => {
    if (!states.has(key)) states.set(key, ref(init()))
    return states.get(key)
  })
  const me = ref(options.me === undefined ? { id: 9, company: { id: 3 } } : options.me)
  vi.stubGlobal('location', { protocol: options.protocol ?? 'https:' })
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useMe', () => ({ me }))
  vi.stubGlobal('useCookie', useCookie)
  vi.stubGlobal('useState', useState)
  return { cookieRef, useCookie, useState, me }
}

function runOnServer(options: { tenancyMode?: string; requestUrl: string }) {
  if (options.tenancyMode === undefined) delete process.env.LIWAN_TENANCY_MODE
  else process.env.LIWAN_TENANCY_MODE = options.tenancyMode
  const cookieRef = ref<RecentRecordsCookie | null>(null)
  const useCookie = vi.fn(() => cookieRef)
  const states = new Map<string, ReturnType<typeof ref>>()
  const useState = vi.fn((key: string, init: () => unknown) => {
    if (!states.has(key)) states.set(key, ref(init()))
    return states.get(key)
  })
  const me = ref({ id: 9, company: { id: 3 } })
  const exports: Record<string, unknown> = {}
  new Function(
    'exports',
    'RECENT_RECORDS_COOKIE_PREFIX',
    'recentRecordsOwner',
    'rememberRecentRecord',
    'savedRecentRecords',
    'computed',
    'useMe',
    'useCookie',
    'useState',
    'useRequestURL',
    ssrJs,
  )(
    exports,
    RECENT_RECORDS_COOKIE_PREFIX,
    recentRecordsOwner,
    rememberRecentRecord,
    savedRecentRecords,
    computed,
    () => ({ me }),
    useCookie,
    useState,
    () => new URL(options.requestUrl),
  )
  ;(exports.useRecentRecords as (kind: string) => unknown)('project')
  return { useCookie }
}

afterEach(() => {
  vi.unstubAllGlobals()
  if (originalTenancyMode === undefined) delete process.env.LIWAN_TENANCY_MODE
  else process.env.LIWAN_TENANCY_MODE = originalTenancyMode
})

describe('useRecentRecords', () => {
  it('marks the cookie Secure over HTTPS and bounds its lifetime to 30 days', () => {
    const { useCookie } = setup({ protocol: 'https:' })
    useRecentRecords('project')
    expect(useCookie).toHaveBeenCalledWith('liwan-recent-project', expect.objectContaining({
      path: '/',
      sameSite: 'lax',
      secure: true,
      maxAge: RECENT_RECORDS_MAX_AGE,
    }))
    expect(RECENT_RECORDS_MAX_AGE).toBe(60 * 60 * 24 * 30)
  })

  it('leaves Secure false on plain HTTP so local development keeps first-paint cookies', () => {
    const { useCookie } = setup({ protocol: 'http:' })
    useRecentRecords('project')
    expect(useCookie).toHaveBeenCalledWith('liwan-recent-project', expect.objectContaining({
      secure: false,
      maxAge: RECENT_RECORDS_MAX_AGE,
    }))
  })

  it('marks the cookie Secure during SSR in shared SaaS mode even when the internal hop is plain HTTP', () => {
    const { useCookie } = runOnServer({ tenancyMode: 'shared', requestUrl: 'http://tenant.example.test/projects' })
    expect(useCookie).toHaveBeenCalledWith('liwan-recent-project', expect.objectContaining({
      secure: true,
      sameSite: 'lax',
      maxAge: RECENT_RECORDS_MAX_AGE,
    }))
  })

  it('follows the request URL protocol during SSR in dedicated mode', () => {
    const httpsRun = runOnServer({ tenancyMode: 'dedicated', requestUrl: 'https://tenant.example.test/projects' })
    expect(httpsRun.useCookie).toHaveBeenCalledWith('liwan-recent-project', expect.objectContaining({ secure: true }))

    const httpRun = runOnServer({ tenancyMode: 'dedicated', requestUrl: 'http://localhost:3000/projects' })
    expect(httpRun.useCookie).toHaveBeenCalledWith('liwan-recent-project', expect.objectContaining({ secure: false }))
  })

  it('hydrates initial items from the cookie for the signed-in owner and persists updates', () => {
    const { cookieRef, me } = setup({
      initialCookie: { owner: '3:9', items: [{ id: 12, name: 'Alpha' }] },
    })
    const recent = useRecentRecords('project')
    expect(recent.items.value).toEqual([{ id: 12, name: 'Alpha' }])

    recent.remember({ id: 15, name: 'Beta' })
    expect(recent.items.value).toEqual([{ id: 15, name: 'Beta' }, { id: 12, name: 'Alpha' }])
    expect(cookieRef.value).toEqual({
      owner: '3:9',
      items: [{ id: 15, name: 'Beta' }, { id: 12, name: 'Alpha' }],
    })

    // A signed-out caller does not overwrite the cookie.
    me.value = null
    recent.remember({ id: 99, name: 'Ignored' })
    expect(recent.items.value).toEqual([])
    expect(cookieRef.value?.items).toEqual([{ id: 15, name: 'Beta' }, { id: 12, name: 'Alpha' }])
  })
})
