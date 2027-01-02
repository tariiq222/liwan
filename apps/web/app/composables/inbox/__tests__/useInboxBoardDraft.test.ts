import { QueryClient, VueQueryPlugin, useQuery } from '@tanstack/vue-query'
import { renderToString } from '@vue/server-renderer'
import { createSSRApp, defineComponent, h, nextTick, ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { useInboxBoardDraft } from '../useInboxBoardDraft'

vi.mock('@/composables/useApi', () => import('../../useApi'))

interface Stored { name: string; policy: string | null }
const stored = ref<Stored | undefined>({ name: 'Sales', policy: null })
/** The composable inside a component on the server, whose query answers after its setup. */
async function server(answer: Stored) {
  const panel = defineComponent({
    setup() {
      const query = useQuery({ queryKey: ['stored'], queryFn: async () => { await new Promise(done => setTimeout(done, 5)); return answer } })
      const { draft } = useInboxBoardDraft(() => query.data.value, (value: Stored) => ({ ...value }), () => false)
      return () => h('p', draft.value?.name ?? 'loading')
    },
  })
  return renderToString(createSSRApp({ render: () => h(panel) }).use(VueQueryPlugin, { queryClient: new QueryClient() }))
}

describe('the draft of a board panel', () => {
  it('is drawn by the server with the stored values, as the browser draws it first', async () => {
    expect(await server({ name: 'Sales', policy: null })).toBe('<p>Sales</p>')
  })

  it('names only the fields that were edited', async () => {
    const app = createSSRApp({
      setup() {
        const { draft, dirty, reset, changes } = useInboxBoardDraft(() => stored.value, (value: Stored) => ({ ...value }), () => false)
        draft.value!.policy = 'manual'
        expect([dirty.value, changes()]).toEqual([true, { policy: 'manual' }])
        reset()
        expect([dirty.value, changes()]).toEqual([false, {}])
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: new QueryClient() })
    await renderToString(app)
    await nextTick()
    expect.assertions(2)
  })
})
