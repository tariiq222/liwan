import { describe, expect, it } from 'vitest'
import { ApiError } from '../../composables/useApi'
import { accessErrorMessage, accessSaveError } from '../accessErrors'

const messages: Record<string, string> = {
  'errors.generic': 'generic',
  'access.errors.conflict': 'conflict text',
  'access.errors.weakPassword': 'weak',
  'access.errors.last_access_admin': 'last admin',
  'access.errors.self_access_change': 'self change text',
  'access.errors.role_disabled': 'role disabled text',
  'access.errors.role_name_exists': 'role name exists text',
  'access.errors.role_state_unchanged': 'role state unchanged text',
  'access.errors.user_already_active': 'user already active text',
  'access.errors.user_already_disabled': 'user already disabled text',
  'access.errors.self_grant_restricted_no_branch': 'self grant text',
}
const t = (key: string) => messages[key] ?? key

describe('access error messages', () => {
  it('translates a known code, even on a 409', () => {
    expect(accessErrorMessage(new ApiError(409, 'last_access_admin', 'raw'), t)).toBe('last admin')
  })
  it.each([
    ['role_name_exists', 'role name exists text'],
    ['role_state_unchanged', 'role state unchanged text'],
    ['user_already_active', 'user already active text'],
    ['user_already_disabled', 'user already disabled text'],
  ])('translates 409 %s to its specific message instead of generic conflict', (code, expected) => {
    const translated = accessErrorMessage(new ApiError(409, code, 'raw'), t)
    expect(translated).toBe(expected)
    expect(translated).not.toBe('conflict text')
  })
  it('translates self_access_change and role_disabled, not the raw code', () => {
    expect(accessErrorMessage(new ApiError(422, 'self_access_change', 'self_access_change'), t)).toBe('self change text')
    expect(accessErrorMessage(new ApiError(422, 'role_disabled', 'role_disabled'), t)).toBe('role disabled text')
  })
  it('translates a refused self-grant, which the server answers with 403', () => {
    const error = new ApiError(403, 'self_grant_restricted', 'raw', 'assignments', { roles: ['hr_manager'], permissions: ['hr.employees.read'] })
    expect(accessErrorMessage(error, t)).toBe('self grant text')
    expect(accessSaveError(error, t)).toMatchObject({ status: 403, code: 'self_grant_restricted', field: 'assignments', message: 'self grant text' })
  })
  it('builds the missing-dependency text from the named permissions in details', () => {
    const named = (key: string, params?: Record<string, unknown>) => key === 'access.errors.missingDependencyNamed' ? `${params?.permission} needs ${params?.missing}` : key
    const error = new ApiError(422, 'missing_dependency', 'x', 'permissions', { permission_name: 'A', missing_name: 'B' })
    expect(accessErrorMessage(error, named)).toBe('A needs B')
    expect(accessErrorMessage(new ApiError(422, 'missing_dependency', 'plain'), t)).toBe('plain')
  })
  it('maps weak_password to its text', () => {
    expect(accessErrorMessage(new ApiError(422, 'weak_password', 'raw'), t)).toBe('weak')
  })
  it('falls back to the conflict text for a 409 with an unknown code, then to the server message', () => {
    expect(accessErrorMessage(new ApiError(409, 'other', 'raw'), t)).toBe('conflict text')
    expect(accessErrorMessage(new ApiError(422, 'missing_dependency', 'server text'), t)).toBe('server text')
    expect(accessErrorMessage(new ApiError(500, '', ''), t)).toBe('generic')
  })
  it('answers the generic text for anything that is not an ApiError', () => {
    expect(accessErrorMessage(new Error('x'), t)).toBe('generic')
  })
  it('rethrows the same status, code and field with the translated message, and leaves a network failure alone', () => {
    const saved = accessSaveError(new ApiError(409, 'last_access_admin', 'raw', 'roles'), t) as ApiError
    expect(saved).toMatchObject({ status: 409, code: 'last_access_admin', field: 'roles', message: 'last admin' })
    const offline = new ApiError(0, 'network', 'offline')
    expect(accessSaveError(offline, t)).toBe(offline)
  })
})
