import { QueryClient, useQuery } from '@tanstack/vue-query'
import { computed, effectScope, nextTick, ref } from 'vue'
import { describe, expect, it } from 'vitest'
import { useVisitedSettingsParts } from '../useVisitedSettingsParts'

const settle = async () => { await nextTick(); await new Promise(resolve => setTimeout(resolve, 0)) }

describe('settings panel reads', () => {
  it('requests only visited panels, retains earlier data and permits invalidation while hidden', async () => {
    const scope = effectScope()
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const tab = ref('leave')
    const parts = ref([{ id: 'leave' }, { id: 'payroll' }, { id: 'warnings' }])
    const requests: string[] = []
    try {
      const queries = scope.run(() => {
        const enabled = useVisitedSettingsParts(parts, id => id === tab.value)
        return parts.value.map(({ id }) => useQuery({
          queryKey: ['test-settings', id], enabled: computed(() => enabled(id)),
          queryFn: async () => { requests.push(id); return { id, revision: 1 } },
        }, client))
      })!
      await settle()
      expect(requests).toEqual(['leave'])
      tab.value = 'payroll'
      await settle()
      expect(requests).toEqual(['leave', 'payroll'])
      tab.value = 'leave'
      await settle()
      expect(requests).toEqual(['leave', 'payroll'])
      expect(queries[1]!.data.value).toEqual({ id: 'payroll', revision: 1 })
      await client.invalidateQueries({ queryKey: ['test-settings', 'payroll'] })
      expect(requests).toEqual(['leave', 'payroll', 'payroll'])
      parts.value = [{ id: 'leave' }]
      await settle()
      await client.invalidateQueries({ queryKey: ['test-settings', 'payroll'] })
      expect(requests).toEqual(['leave', 'payroll', 'payroll'])
      parts.value = [{ id: 'leave' }, { id: 'payroll' }]
      await settle()
      await client.invalidateQueries({ queryKey: ['test-settings', 'payroll'] })
      expect(requests).toEqual(['leave', 'payroll', 'payroll'])
    } finally { scope.stop(); client.clear() }
  })

  it('does not carry visits into another mounted session or company page lifetime', () => {
    const parts = ref([{ id: 'leave' }, { id: 'payroll' }])
    const tab = ref('payroll')
    const firstScope = effectScope()
    const first = firstScope.run(() => useVisitedSettingsParts(parts, id => id === tab.value))!
    tab.value = 'leave'
    expect(first('payroll')).toBe(true)
    firstScope.stop()
    const nextScope = effectScope()
    try {
      const next = nextScope.run(() => useVisitedSettingsParts(parts, id => id === tab.value))!
      expect(next('leave')).toBe(true)
      expect(next('payroll')).toBe(false)
    } finally { nextScope.stop() }
  })
})
