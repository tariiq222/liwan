import { describe, expect, it, vi } from 'vitest'
import { createSSRApp, h, ref, watch } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { parse, stringify } from 'devalue'
import { QueryCache, QueryClient, VueQueryPlugin, dehydrate, hydrate, useQuery } from '@tanstack/vue-query'
import { ApiError } from '../../composables/useApi'
import { restoreDehydratedErrors, serializeDehydratedErrors, settleServerQueries, useSsrQuerySeed } from '../vueQuerySsr'

describe('settleServerQueries', () => {
  it.each([0, 200])('takes only one full snapshot for 2000 idle components with %s cached queries', async (count) => {
    const client = new QueryClient()
    for (let index = 0; index < count; index += 1) client.setQueryData(['cached', index], index)
    const snapshots = vi.spyOn(client.getQueryCache(), 'getAll')

    for (let component = 0; component < 2000; component += 1) await settleServerQueries(client)

    expect(snapshots).toHaveBeenCalledTimes(1)
    snapshots.mockRestore()
    client.clear()
  })

  it('keeps delayed SSR data in agreement with the hydrated client cache', async () => {
    const serverClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const Root = {
      setup() {
        const query = useQuery({
          queryKey: ['hydration-regression'],
          queryFn: async () => {
            await new Promise(resolve => setTimeout(resolve, 5))
            return 'server data'
          },
        })
        return { query }
      },
      template: '<p>{{ query.data || "loading" }}</p>',
    }
    const app = createSSRApp(Root)
    app.use(VueQueryPlugin, { queryClient: serverClient })
    app.mixin({ serverPrefetch: () => settleServerQueries(serverClient) })

    const html = await renderToString(app)
    const state = dehydrate(serverClient)
    const clientClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    hydrate(clientClient, state)

    expect(html).toContain('server data')
    expect(clientClient.getQueryData(['hydration-regression'])).toBe('server data')
  })

  it('seeds a ref after SSR query settlement when an immediate watcher cannot rerun', async () => {
    const serverClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const Root = {
      setup() {
        const query = useQuery({
          queryKey: ['hydration-ref-regression'],
          queryFn: async () => 'server field value',
        })
        const field = ref('')
        watch(query.data, data => { if (data) field.value = data }, { immediate: true })
        useSsrQuerySeed(query, data => { field.value = data })
        return { field }
      },
      template: '<input :value="field">',
    }
    const app = createSSRApp(Root)
    app.use(VueQueryPlugin, { queryClient: serverClient })
    app.mixin({ serverPrefetch: () => settleServerQueries(serverClient) })

    expect(await renderToString(app)).toContain('value="server field value"')
  })

  it('renders a new form with a disabled optional query without fetching or hanging', async () => {
    const client = new QueryClient()
    let fetched = false
    const app = createSSRApp({
      setup() {
        const query = useQuery({ queryKey: ['optional-series'], enabled: false, queryFn: async () => { fetched = true; return 'series' } })
        const field = ref('new form')
        useSsrQuerySeed(query, value => { field.value = value })
        return { field }
      },
      template: '<p>{{ field }}</p>',
    })
    app.use(VueQueryPlugin, { queryClient: client })
    app.mixin({ serverPrefetch: () => settleServerQueries(client) })
    expect(await renderToString(app)).toContain('new form')
    expect(fetched).toBe(false)
  })

  it('waits for delayed data and a query enabled by that result', async () => {
    const client = new QueryClient({
      queryCache: new QueryCache({
        onSuccess: (_data, query) => {
          if (query.queryKey[0] === 'parent') {
            void client.prefetchQuery({
              queryKey: ['dependent'],
              queryFn: async () => {
                await new Promise(resolve => setTimeout(resolve, 5))
                return 'dependent result'
              },
            })
          }
        },
      }),
    })
    const snapshots = vi.spyOn(client.getQueryCache(), 'getAll')
    void client.prefetchQuery({ queryKey: ['parent'], queryFn: async () => 'parent result' })

    await settleServerQueries(client)

    expect(client.getQueryData(['parent'])).toBe('parent result')
    expect(client.getQueryData(['dependent'])).toBe('dependent result')
    expect(snapshots).toHaveBeenCalledTimes(1)
    snapshots.mockRestore()
    client.clear()
  })

  it('contains query failures so the error result can be rendered and dehydrated', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    void client.prefetchQuery({ queryKey: ['failed'], queryFn: async () => { throw new Error('request failed') } })

    await expect(settleServerQueries(client)).resolves.toBeUndefined()
    expect(client.getQueryState(['failed'])).toMatchObject({ status: 'error', fetchStatus: 'idle' })
    client.clear()
  })

  it('preserves structured API errors across the SSR payload boundary', async () => {
    const source = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    await expect(source.fetchQuery({
      queryKey: ['structured-error'],
      queryFn: async () => { throw new ApiError(403, 'forbidden', 'Not allowed') },
    })).rejects.toBeInstanceOf(ApiError)

    const dehydrated = serializeDehydratedErrors(dehydrate(source, {
      shouldDehydrateQuery: query => query.state.status === 'error',
    }))
    const restored = restoreDehydratedErrors(parse(stringify(dehydrated)) as typeof dehydrated)
    const error = restored.queries[0]?.state.error
    const failureReason = restored.queries[0]?.state.fetchFailureReason

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 403, code: 'forbidden', message: 'Not allowed' })
    expect(failureReason).toBeInstanceOf(ApiError)
    expect(failureReason).toMatchObject({ status: 403, code: 'forbidden' })
  })

  it('keeps the SSR error branch stable while the client restores its query cache', async () => {
    const server = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const Component = {
      setup() {
        const query = useQuery({ queryKey: ['missing-record'], queryFn: async () => { throw new ApiError(404, 'not_found', 'Record not found') } })
        return () => h('p', query.error.value?.message ?? 'loading')
      },
    }
    const app = createSSRApp(Component)
    app.use(VueQueryPlugin, { queryClient: server })
    app.mixin({ serverPrefetch: () => settleServerQueries(server) })
    const html = await renderToString(app)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, retryOnMount: false } } })
    client.isRestoring!.value = true
    hydrate(client, restoreDehydratedErrors(parse(stringify(serializeDehydratedErrors(dehydrate(server, { shouldDehydrateQuery: () => true }))))))
    const firstClientTree = createSSRApp(Component)
    firstClientTree.use(VueQueryPlugin, { queryClient: client })
    expect(html).toContain('Record not found')
    expect(await renderToString(firstClientTree)).toBe(html)
    expect(client.isFetching()).toBe(0)
  })

  it('does not wait for disabled or already settled queries', async () => {
    const client = new QueryClient()
    client.getQueryCache().build(client, { queryKey: ['disabled'] })
    client.setQueryData(['settled'], 'cached')
    await expect(settleServerQueries(client)).resolves.toBeUndefined()
    expect(client.getQueryState(['disabled'])).toMatchObject({ status: 'pending', fetchStatus: 'idle' })
    expect(client.getQueryData(['settled'])).toBe('cached')
    client.clear()
  })

  it('tracks fetches started after an idle settlement, including retries and refetches', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: 1, retryDelay: 0 } } })
    await settleServerQueries(client)
    let attempts = 0
    void client.prefetchQuery({
      queryKey: ['later'],
      queryFn: async () => {
        attempts += 1
        if (attempts === 1) throw new Error('retry once')
        return attempts
      },
    })
    await settleServerQueries(client)
    expect(client.getQueryData(['later'])).toBe(2)

    void client.refetchQueries({ queryKey: ['later'] })
    await settleServerQueries(client)
    expect(client.getQueryData(['later'])).toBe(3)
    client.clear()
  })

  it('settles a replacement after removal and cancellation of the previous fetch', async () => {
    const client = new QueryClient()
    await settleServerQueries(client)
    void client.prefetchQuery({ queryKey: ['replace'], queryFn: () => new Promise(() => {}) })
    await client.cancelQueries({ queryKey: ['replace'] })
    await settleServerQueries(client)
    void client.prefetchQuery({ queryKey: ['replace'], queryFn: () => new Promise(() => {}) })
    client.removeQueries({ queryKey: ['replace'] })
    void client.prefetchQuery({
      queryKey: ['replace'],
      queryFn: async () => {
        await new Promise(resolve => setTimeout(resolve, 5))
        return 'replacement'
      },
    })

    await settleServerQueries(client)

    expect(client.getQueryData(['replace'])).toBe('replacement')
    client.clear()
    await settleServerQueries(client)
  })

  it('retains the 16-pass limit when every settled query enables another query', async () => {
    const client = new QueryClient({
      queryCache: new QueryCache({
        onSuccess: (_data, query) => {
          const index = Number(query.queryKey[1])
          if (index < 20) startQuery(index + 1)
        },
      }),
    })
    function startQuery(index: number) {
      void client.prefetchQuery({
        queryKey: ['chain', index],
        queryFn: async () => {
          await new Promise(resolve => setTimeout(resolve, 0))
          return index
        },
      })
    }
    startQuery(0)

    try {
      await settleServerQueries(client)
      expect(client.getQueryData(['chain', 15])).toBe(15)
      expect(client.getQueryState(['chain', 16])).toMatchObject({ status: 'pending', fetchStatus: 'fetching' })
      expect(client.getQueryState(['chain', 17])).toBeUndefined()
    } finally {
      client.clear()
    }
  })

  it('does not await or expose a different client cache', async () => {
    const first = new QueryClient()
    const second = new QueryClient()
    await settleServerQueries(first)
    await settleServerQueries(second)
    let finish!: (value: string) => void
    const pending = first.prefetchQuery({ queryKey: ['same-key'], queryFn: () => new Promise<string>(resolve => { finish = resolve }) })
    void second.prefetchQuery({ queryKey: ['same-key'], queryFn: async () => 'second data' })

    try {
      await settleServerQueries(second)
      expect(second.getQueryData(['same-key'])).toBe('second data')
      expect(first.getQueryState(['same-key'])).toMatchObject({ status: 'pending', fetchStatus: 'fetching' })
      finish('first data')
      await settleServerQueries(first)
      expect(first.getQueryData(['same-key'])).toBe('first data')
    } finally {
      finish('first data')
      await pending
      first.clear()
      second.clear()
    }
  })
})
