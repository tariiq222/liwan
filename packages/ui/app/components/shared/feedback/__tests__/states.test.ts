import { h } from 'vue'
import { describe, expect, it } from 'vitest'
import * as errorState from '../../../../utils/errorState'
import { renderShared } from '../../../../../test/helpers/renderShared'

const modules = { '../../../utils/errorState': errorState }

describe('LoadingSkeleton', () => {
  it('announces one loading status and shows one Sadu mark above three layout rows', async () => {
    const html = await renderShared('LoadingSkeleton')
    expect(html).toContain('role="status"')
    expect(html).toContain('aria-label="app.loading"')
    expect(html).toContain('data-slot="loading-skeleton"')
    expect(html).toContain('data-variant="rows"')
    expect(html.match(/data-slot="sadu-loader"/g)).toHaveLength(1)
    expect(html.match(/role="status"/g)).toHaveLength(1)
    expect(html.match(/<div class="h-12"/g)).toHaveLength(3)
  })

  it.each(['record', 'cards'] as const)('renders the %s variant', async variant => {
    const html = await renderShared('LoadingSkeleton', { variant, count: 4 })
    expect(html).toContain(`data-variant="${variant}"`)
    expect(html.match(/data-slot="sadu-loader"/g)).toHaveLength(1)
    expect(html.match(/role="status"/g)).toHaveLength(1)
  })
})

describe('SaduLoader', () => {
  it('can decorate an already announced loading surface without another status', async () => {
    const html = await renderShared('SaduLoader', { decorative: true })
    expect(html).toContain('data-slot="sadu-loader"')
    expect(html).toContain('aria-hidden="true"')
    expect(html).not.toContain('role="status"')
    expect(html).not.toContain('aria-label')
  })

  it('is one status with the courtyard and its four lighting triangles by default', async () => {
    const html = await renderShared('SaduLoader')
    expect(html.match(/role="status"/g)).toHaveLength(1)
    expect(html).toContain('aria-label="app.loading"')
    expect(html).toContain('data-variant="mark"')
    expect(html.match(/class="liwan-sadu-lit"/g)).toHaveLength(4)
    expect(html).toContain('animation-delay:1200ms')
  })

  it('shows five Sadu dots inline, under its own label', async () => {
    const html = await renderShared('SaduLoader', { variant: 'dots', label: 'Thinking' })
    expect(html).toContain('aria-label="Thinking"')
    expect(html.match(/class="liwan-sadu-pulse"/g)).toHaveLength(5)
  })
})

describe('ErrorState', () => {
  it.each([
    [{ status: 500 }, 'errors.generic'],
    [{ status: 409 }, 'errors.conflict'],
    [undefined, 'errors.generic'],
  ])('titles %o as %s and offers a retry', async (error, title) => {
    const html = await renderShared('ErrorState', { error }, {}, { modules })
    expect(html).toContain('role="alert"')
    expect(html).toContain('data-slot="error-state"')
    expect(html).toContain(title)
    expect(html).toMatch(/<button[^>]*>app\.retry<\/button>/)
  })

  it('takes an explicit title over the mapped one', async () => {
    expect(await renderShared('ErrorState', { error: { status: 409 }, title: 'Custom' }, {}, { modules })).toContain('Custom')
  })

  it('keeps retry disabled until hydration', async () => {
    const html = await renderShared('ErrorState', {}, {}, { modules, hydrated: false })
    expect(html).toMatch(/<button[^>]*disabled[^>]*>app\.retry/)
  })
})

describe('ForbiddenState and NotFoundState', () => {
  it('names the missing permission, with an optional explanation', async () => {
    const html = await renderShared('ForbiddenState', { description: 'Ask an admin' })
    expect(html).toContain('data-slot="forbidden-state"')
    expect(html).toContain('errors.forbidden')
    expect(html).toContain('Ask an admin')
    expect(html).not.toContain('<button')
  })

  it('shows the not-found title and a back link only when there is a target', async () => {
    const bare = await renderShared('NotFoundState')
    expect(bare).toContain('data-slot="not-found-state"')
    expect(bare).toContain('errors.notFound')
    expect(bare).not.toContain('<a')
    const linked = await renderShared('NotFoundState', { backTo: '/projects', backLabel: 'Projects' })
    expect(linked).toMatch(/<a[^>]*href="\/projects"[^>]*>.*Projects/s)
  })
})

describe('EmptyState icon', () => {
  it('shows the default icon tile, a given icon, the slot in the same tile, and nothing when compact', async () => {
    const plain = await renderShared('EmptyState', { title: 'Nothing here' })
    expect(plain).toMatch(/data-slot="empty-icon"[^>]*aria-hidden="true"/)
    expect(plain).toContain('i-lucide-inbox')
    expect(plain).not.toContain('sadu-tree')
    expect(await renderShared('EmptyState', { title: 'Nothing here', icon: 'i-lucide-paperclip' })).toContain('i-lucide-paperclip')
    const slotted = await renderShared('EmptyState', { title: 'Nothing here' }, { icon: () => h('span', 'custom') })
    expect(slotted).toContain('data-slot="empty-icon"')
    expect(slotted).toContain('custom')
    expect(slotted).not.toContain('i-lucide-inbox')
    expect(await renderShared('EmptyState', { title: 'Nothing here', compact: true })).not.toContain('empty-icon')
  })
})

describe('EmptyState bordered', () => {
  it('is the dashed placeholder by default and a filled one with bordered', async () => {
    const dashed = await renderShared('EmptyState', { title: 'Nothing here' })
    expect(dashed).toContain('border-dashed')
    expect(dashed).not.toContain('data-bordered')
    const card = await renderShared('EmptyState', { title: 'Nothing here', bordered: true })
    expect(card).toContain('data-bordered="true"')
    expect(card).toContain('border-dashed')
    expect(card).toContain('bg-default')
    expect(card).toContain('rounded-surface')
  })
})
