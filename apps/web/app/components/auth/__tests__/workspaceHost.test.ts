import { describe, expect, it } from 'vitest'
import { findWorkspaceUrlFromOrigin, workspaceLoginUrl, workspaceSuffixFromHost } from '../workspaceHost'

describe('workspace host helpers', () => {
  it('derives the workspace suffix by stripping only an explicit app. prefix and returns null for local or IP hosts', () => {
    expect(workspaceSuffixFromHost('app.liwan.example')).toBe('.liwan.example')
    expect(workspaceSuffixFromHost('app.staging.liwan.test')).toBe('.staging.liwan.test')
    expect(workspaceSuffixFromHost('app.liwan.com.test')).toBe('.liwan.com.test')
    // A 3-label ccTLD apex must keep its full apex instead of stripping into `.com.test`.
    expect(workspaceSuffixFromHost('liwan.com.test')).toBe('.liwan.com.test')
    expect(workspaceSuffixFromHost('liwan.example')).toBe('.liwan.example')
    expect(workspaceSuffixFromHost('localhost')).toBeNull()
    expect(workspaceSuffixFromHost('127.0.0.1')).toBeNull()
    expect(workspaceSuffixFromHost('[::1]')).toBeNull()
    expect(workspaceSuffixFromHost('')).toBeNull()
  })

  it('builds a sanitized direct login URL only for valid slugs on a hosted domain', () => {
    const prod = new URL('https://app.liwan.example/find-workspace')
    const staging = new URL('https://app.staging.liwan.test/find-workspace')
    const ccTld = new URL('https://app.liwan.com.test/find-workspace')
    const local = new URL('http://localhost:3000/find-workspace')

    expect(workspaceLoginUrl('acme-co', prod)).toBe('https://acme-co.liwan.example/login')
    expect(workspaceLoginUrl('  Acme-Co  ', staging)).toBe('https://acme-co.staging.liwan.test/login')
    expect(workspaceLoginUrl('acme-co', ccTld)).toBe('https://acme-co.liwan.com.test/login')
    expect(workspaceLoginUrl('acme-co', local)).toBeNull()

    for (const invalid of ['', 'ab', '123', '-acme', 'acme-', 'acme--co', 'acme.evil', 'acme/x', 'acme?a=1', 'شركة']) {
      expect(workspaceLoginUrl(invalid, prod), invalid).toBeNull()
    }
  })

  it('builds /find-workspace only from a valid http/https configured public origin', () => {
    expect(findWorkspaceUrlFromOrigin('https://app.liwan.example')).toBe('https://app.liwan.example/find-workspace')
    expect(findWorkspaceUrlFromOrigin('https://app.staging.liwan.test/some/path?x=1')).toBe('https://app.staging.liwan.test/find-workspace')
    expect(findWorkspaceUrlFromOrigin('http://localhost:3000')).toBe('http://localhost:3000/find-workspace')

    for (const invalid of [null, undefined, '', '   ', 'not-a-url', 'javascript:alert(1)', 'ftp://app.liwan.example']) {
      expect(findWorkspaceUrlFromOrigin(invalid), String(invalid)).toBeNull()
    }
  })
})
