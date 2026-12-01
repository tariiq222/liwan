import { describe, expect, it } from 'vitest'
import { findWorkspaceUrl, workspaceLoginUrl, workspaceSuffixFromHost } from '../workspaceHost'

describe('workspace host helpers', () => {
  it('derives the workspace suffix from a hosted domain and returns null for local or IP hosts', () => {
    expect(workspaceSuffixFromHost('app.liwan.example')).toBe('.liwan.example')
    expect(workspaceSuffixFromHost('app.staging.liwan.test')).toBe('.staging.liwan.test')
    expect(workspaceSuffixFromHost('acme.liwan.example')).toBe('.liwan.example')
    expect(workspaceSuffixFromHost('liwan.example')).toBe('.liwan.example')
    expect(workspaceSuffixFromHost('localhost')).toBeNull()
    expect(workspaceSuffixFromHost('127.0.0.1')).toBeNull()
    expect(workspaceSuffixFromHost('')).toBeNull()
  })

  it('builds a sanitized direct login URL only for valid slugs on a hosted domain', () => {
    const prod = new URL('https://app.liwan.example/find-workspace')
    const staging = new URL('https://app.staging.liwan.test/find-workspace')
    const local = new URL('http://localhost:3000/find-workspace')

    expect(workspaceLoginUrl('acme-co', prod)).toBe('https://acme-co.liwan.example/login')
    expect(workspaceLoginUrl('  Acme-Co  ', staging)).toBe('https://acme-co.staging.liwan.test/login')
    expect(workspaceLoginUrl('acme-co', local)).toBeNull()

    for (const invalid of ['', 'ab', '123', '-acme', 'acme-', 'acme--co', 'acme.evil', 'acme/x', 'acme?a=1', 'شركة']) {
      expect(workspaceLoginUrl(invalid, prod), invalid).toBeNull()
    }
  })

  it('points a tenant login page back to the common host find-workspace page', () => {
    expect(findWorkspaceUrl(new URL('https://acme.liwan.example/login'))).toBe('https://app.liwan.example/find-workspace')
    expect(findWorkspaceUrl(new URL('https://acme.staging.liwan.test/login'))).toBe('https://app.staging.liwan.test/find-workspace')
    expect(findWorkspaceUrl(new URL('https://app.liwan.example/login'))).toBe('/find-workspace')
    expect(findWorkspaceUrl(new URL('http://localhost:3000/login'))).toBe('/find-workspace')
  })
})
