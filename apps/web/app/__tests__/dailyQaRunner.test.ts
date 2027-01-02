// @vitest-environment node
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { chromium, type Browser, type BrowserContext } from 'playwright'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { runCase, type Harness, type Outcome, type QaCase, type Step } from '../../e2e/daily/runner'

// The daily QA runner against synthetic pages: every request is answered here, no server and no Odoo.
const ORIGIN = 'http://localhost:4599'
const errors = (JSON.parse(readFileSync(resolve(import.meta.dirname, '../../i18n/locales/ar/common.json'), 'utf8')) as {
  errors: Record<'pageForbiddenTitle' | 'pageNotFoundTitle' | 'pageErrorTitle', string> & { sectionDisabled: { title: string } }
}).errors

const appError = (title: string) => `<section data-testid="app-error"><h1>${title}</h1></section>`
// The button reads first, then writes twice, and says which of the writes arrived.
const FORM = `<button>حفظ</button><output></output><script>
  const send = (method, path) => fetch(path, { method }).then(() => 'وصل', () => 'سقط')
  document.querySelector('button').onclick = async () => {
    const read = await send('GET', '/api/read')
    const first = await send('POST', '/api/write')
    const second = await send('POST', '/api/write')
    document.querySelector('output').textContent = read + '-' + first + '-' + second
  }
</script>`
const PAGES: Record<string, string> = {
  '/open': '<main>محتوى</main>',
  '/forbidden': appError(errors.pageForbiddenTitle),
  '/disabled': `<section data-testid="section-disabled"><h1>${errors.sectionDisabled.title}</h1></section>`,
  '/locked': '<section data-testid="locked-application">مقفل</section>',
  '/missing': appError(errors.pageNotFoundTitle),
  '/broken': appError(errors.pageErrorTitle),
  '/expired': '<script>location.replace("/login")</script>',
  '/login': '<main>دخول</main>',
  '/assistant': '<main>مساعد</main><script>fetch("/api/ai/runs")</script>',
  '/moved': '<script>location.replace("/moved/channels/1")</script>',
  '/moved/channels/1': '<main>قناة</main>',
  '/form': FORM,
  '/dialog': '<button onclick="document.querySelector(\'output\').textContent = \'فُتح\'">جديد</button><output></output><p>ثابت</p>',
  '/read-only': '<button onclick="fetch(\'/api/read\')">حفظ</button>',
}

let browser: Browser

beforeAll(async () => {
  browser = await chromium.launch({ headless: true })
}, 30_000)
afterAll(async () => {
  await browser?.close()
})

/** Serves PAGES; `visits` counts page loads per path, and `flaky` is forbidden on its first load only. */
function harness(overrides: Partial<Harness> = {}) {
  const visits: Record<string, number> = {}
  const built: Harness = {
    origin: ORIGIN,
    session: () => undefined,
    signIn: async () => undefined,
    stepTimeout: 2_000,
    async prepare(context: BrowserContext) {
      await context.route('**/*', (route) => {
        const { pathname } = new URL(route.request().url())
        if (pathname.startsWith('/api/ai/')) return route.fulfill({ status: 503, json: {} })
        if (pathname.startsWith('/api/')) return route.fulfill({ json: {} })
        visits[pathname] = (visits[pathname] ?? 0) + 1
        if (pathname === '/server-error') return route.fulfill({ status: 500, contentType: 'text/html', body: 'x' })
        const body = pathname === '/flaky' ? PAGES[visits[pathname] === 1 ? '/forbidden' : '/open']! : PAGES[pathname]!
        return route.fulfill({ contentType: 'text/html; charset=utf-8', body: `<!doctype html><meta charset="utf-8">${body}` })
      })
    },
    ...overrides,
  }
  return { built, visits }
}

async function run(steps: Step[], expected: string, extra: Partial<QaCase> = {}, overrides: Partial<Harness> = {}) {
  const { built, visits } = harness(overrides)
  const { path } = steps.find(step => step.do === 'goto') as { path: string }
  const qaCase: QaCase = {
    id: 'case', area: 'crm', source: 'smoke', requirement: null, account: 'reader', fingerprint: 'f',
    steps, access: { [path]: expected }, ...extra,
  }
  const outcome: Outcome = await runCase(browser, qaCase, built)
  return { outcome: `${outcome.status} ${outcome.reason}`, visits: visits[path] ?? 0 }
}

const visit = (path: string): Step[] => [{ do: 'goto', path }, { do: 'rendered' }]

describe('daily QA runner: what a visit must lead to', () => {
  it('passes a page that opens or refuses as the account is expected to', async () => {
    expect((await run(visit('/open'), 'open')).outcome).toBe('pass ok')
    expect((await run(visit('/forbidden'), 'deny')).outcome).toBe('pass ok')
    expect((await run(visit('/expired'), '/login', { account: 'anonymous' })).outcome).toBe('pass ok')
  })

  it('fails a forbidden page that should open, after a second try', async () => {
    expect(await run(visit('/forbidden'), 'open')).toEqual({ outcome: 'fail unexpected_deny', visits: 2 })
  })

  it('fails a page that opens for an account it should refuse', async () => {
    expect((await run(visit('/open'), 'deny')).outcome).toBe('fail unexpected_access')
  })

  it('never passes a section or application this stack keeps closed', async () => {
    expect((await run(visit('/disabled'), 'open')).outcome).toBe('blocked section_disabled')
    expect((await run(visit('/disabled'), 'deny')).outcome).toBe('blocked section_disabled')
    expect((await run(visit('/locked'), 'open')).outcome).toBe('blocked plan_closed')
  })

  it('accepts a locked view only where it is expected, and a sub-page of the page itself', async () => {
    expect((await run(visit('/locked'), 'locked')).outcome).toBe('pass ok')
    expect((await run(visit('/open'), 'locked')).outcome).toBe('fail unexpected_access')
    expect((await run(visit('/moved'), 'open')).outcome).toBe('pass ok')
    expect((await run(visit('/expired'), 'open', { account: 'anonymous' })).outcome).toBe('fail unexpected_redirect')
  })

  it('names a missing page, the error page and a server error apart', async () => {
    expect((await run(visit('/missing'), 'open')).outcome).toBe('fail not_found')
    expect((await run(visit('/broken'), 'deny')).outcome).toBe('fail error_page')
    expect((await run(visit('/server-error'), 'open')).outcome).toBe('fail http_500')
  })

  it('reports the assistant this stack does not run as not exercised', async () => {
    expect(await run(visit('/assistant'), 'open')).toEqual({ outcome: 'blocked assistant_not_running', visits: 1 })
  })

  it('reports a failed or lost sign-in and a crashed harness as not exercised', async () => {
    const refused = { signIn: async () => { throw new Error('no') } }
    expect((await run(visit('/open'), 'open', {}, refused)).outcome).toBe('blocked auth_failed')
    expect((await run(visit('/expired'), 'open')).outcome).toBe('blocked signed_out')
    const crashed = { prepare: async () => { throw new Error('boom') } }
    expect((await run(visit('/open'), 'open', {}, crashed)).outcome).toBe('blocked exception')
  })

  it('calls a failure that does not repeat flaky', async () => {
    expect(await run(visit('/flaky'), 'open')).toEqual({ outcome: 'flaky unexpected_deny', visits: 2 })
  })

  it('only lists a model expectation for review, but confirms a repeated access contradiction', async () => {
    const steps: Step[] = [{ do: 'goto', path: '/open' }, { do: 'see', name: 'غير موجود' }]
    expect((await run(steps, 'open', { source: 'ai' })).outcome).toBe('review step_see')
    expect((await run(visit('/forbidden'), 'open', { source: 'ai' })).outcome).toBe('fail unexpected_deny')
  }, 20_000)
})

describe('daily QA runner: permanent and storable cases', () => {
  const press = (name: string): Step => ({ do: 'click', role: 'button', name })
  const steps = (name: string, seen: string): Step[] => [{ do: 'goto', path: '/dialog' }, press(name), { do: 'see', name: seen }]

  it('confirms a permanent case that fails twice, also on a step it can no longer do', async () => {
    const permanent = { source: 'regression' } as const
    expect((await run(steps('جديد', 'غير موجود'), 'open', permanent)).outcome).toBe('fail step_see')
    expect(await run(steps('اختفى', 'فُتح'), 'open', permanent)).toEqual({ outcome: 'fail step_click', visits: 2 })
    expect((await run(steps('اختفى', 'فُتح'), 'open', { source: 'pending' })).outcome).toBe('blocked step_click')
    const refused = { signIn: async () => { throw new Error('no') } }
    expect((await run(steps('جديد', 'فُتح'), 'open', permanent, refused)).outcome).toBe('blocked auth_failed')
  }, 30_000)

  it('marks a storable case that saw its expectation before acting', async () => {
    const outcomes = async (seen: string, source: QaCase['source']) => {
      const { built } = harness()
      const qaCase: QaCase = {
        id: 'case', area: 'crm', source, requirement: null, account: 'reader', fingerprint: 'f',
        steps: steps('جديد', seen), access: { '/dialog': 'open' },
      }
      return runCase(browser, qaCase, built)
    }
    for (const source of ['ai', 'pending'] as const) {
      expect(await outcomes('ثابت', source)).toMatchObject({ status: 'pass', vacuous: true })
      expect(await outcomes('فُتح', source)).not.toHaveProperty('vacuous')
    }
    expect(await outcomes('ثابت', 'regression')).not.toHaveProperty('vacuous')
  }, 30_000)
})

describe('daily QA runner: a dropped write', () => {
  const press: Step = { do: 'click', role: 'button', name: 'حفظ' }

  it('drops the first write only, whatever was read before it', async () => {
    const steps: Step[] = [{ do: 'goto', path: '/form' }, { do: 'drop_next_write' }, press, { do: 'see', name: 'وصل-سقط-وصل' }]
    expect((await run(steps, 'open', { source: 'ai' })).outcome).toBe('pass ok')
  })

  it('does not pass a case whose write fault never met a write', async () => {
    const steps: Step[] = [{ do: 'goto', path: '/read-only' }, { do: 'drop_next_write' }, press, { do: 'see', name: 'حفظ' }]
    expect((await run(steps, 'open', { source: 'ai' })).outcome).toBe('blocked no_write_dropped')
  })
})
