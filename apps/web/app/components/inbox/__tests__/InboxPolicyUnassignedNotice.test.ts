import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import { identity, renderGated } from '../../../utils/__tests__/renderGated'

// One shared box with "assigned conversations only": a new conversation has nobody to see it until it is assigned, and
// automatic distribution is the only thing that assigns it while teams are off. The server decides "teams off" by the policy, never by the lifecycle.
async function notices(policy: string, entitlements: Record<string, boolean>, writable = true, assignment = 'manual') {
  const me = { ...identity(writable, undefined, entitlements['inbox.team'] ? [] : ['inbox.team']), entitlements }
  const drawn = await renderGated({
    file: 'components/inbox/InboxPolicyCard.vue',
    props: { settings: { visibility_policy: policy, retention_months: 24, report_retention_months: 36, assignment_policy: assignment }, canEdit: true, reloadSettings: async () => ({}) },
    hooks: {
      useMe: () => ({ me: Vue.ref(me) }), useSettingsForm: useSettingsForm as never,
      useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }),
    },
  }, writable)
  return drawn.child('UAlert').map(alert => alert.attrs.title)
}
const OFF = { 'inbox.enabled': true, 'inbox.team': false }

describe('the notice of assigned conversations only without the teams module', () => {
  it('stands while the policy has the inbox without teams and assigned only is chosen, read-only or not', async () => {
    expect(await notices('assigned_only', OFF)).toEqual(['inbox.settings.policy.unassignedNotice'])
    expect(await notices('assigned_only', OFF, false)).toEqual(['inbox.settings.policy.unassignedNotice'])
  })

  it.each(['round_robin', 'least_open'])('says nothing once distribution is %s', async (assignment) => {
    expect(await notices('assigned_only', OFF, true, assignment)).toEqual([])
  })

  it.each([
    ['all', OFF],
    ['team', OFF],
    ['assigned_only', { 'inbox.enabled': true, 'inbox.team': true }],
    ['assigned_only', { 'inbox.enabled': false, 'inbox.team': false }],
  ])('says nothing for %s with %o', async (policy, entitlements) => {
    expect(await notices(policy, entitlements)).toEqual([])
  })
})
