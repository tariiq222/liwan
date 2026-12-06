import { describe, expect, it } from 'vitest'
import { createTV } from 'tailwind-variants'

type AppConfigStub = { ui: { tv: Parameters<typeof createTV>[0] } & Record<string, unknown> }
const globals = globalThis as unknown as { defineAppConfig: (config: AppConfigStub) => AppConfigStub }
globals.defineAppConfig = config => config
const { default: appConfig } = await import('../app/app.config') as unknown as { default: AppConfigStub }

const tv = createTV(appConfig.ui.tv)

describe('radius tokens in the tailwind-merge conflict group', () => {
  it('lets rounded-control replace the stock rounded-md', () => {
    const input = tv({ slots: { base: 'rounded-md px-2.5' } })
    expect(input({ class: undefined }).base({ class: 'rounded-control' })).toBe('px-2.5 rounded-control')
  })

  it('lets rounded-inner and rounded-surface replace stock radii', () => {
    expect(tv({ base: 'rounded-lg p-4' })({ class: 'rounded-inner' })).toBe('p-4 rounded-inner')
    expect(tv({ base: 'rounded-xl p-4' })({ class: 'rounded-surface' })).toBe('p-4 rounded-surface')
  })

  it('lets rounded-card replace rounded-xl and rounded-2xl', () => {
    expect(tv({ base: 'rounded-xl p-4' })({ class: 'rounded-card' })).toBe('p-4 rounded-card')
    expect(tv({ base: 'rounded-2xl p-4' })({ class: 'rounded-card' })).toBe('p-4 rounded-card')
  })

  it('lets the size-scale shapes replace the control default', () => {
    for (const shape of ['inner', 'tile']) {
      expect(tv({ base: 'rounded-control p-4' })({ class: `rounded-${shape}` }), shape).toBe(`p-4 rounded-${shape}`)
    }
  })

  it('keeps side-specific radii independent of the token', () => {
    expect(tv({ base: 'rounded-control' })({ class: 'rounded-t-none' })).toBe('rounded-control rounded-t-none')
  })

  it('leaves no stock radius in the control and surface recipes', () => {
    const ui = appConfig.ui as unknown as Record<string, { slots?: Record<string, string> }>
    for (const name of ['input', 'inputNumber', 'textarea', 'select', 'selectMenu', 'checkbox', 'dropdownMenu', 'popover', 'tooltip', 'modal', 'card']) {
      const classes = Object.values(ui[name]?.slots ?? {}).join(' ')
      expect(classes, name).not.toMatch(/\brounded-(sm|md|lg|xl|2xl|3xl)\b/)
    }
  })
})

describe('control heights, checkbox recipe and standalone form layout', () => {
  it('defines checkbox with rounded-tile (no raw Tailwind radius), >=3:1 resting ring, disabled hover guard, and sm/md/lg/xl sizes', () => {
    const checkbox = appConfig.ui.checkbox as {
      slots: { base: string }
      variants: { size: Record<string, { base: string; icon: string; container: string; wrapper: string }> }
    }
    expect(checkbox.slots.base).toContain('rounded-tile')
    expect(checkbox.slots.base).toContain('ring-(--ui-text-muted)/80')
    expect(checkbox.slots.base).toContain('[&:not([disabled],[data-disabled])]:hover:ring-primary')
    expect(checkbox.slots.base).not.toMatch(/\brounded-(sm|md|lg|xl|2xl|3xl)\b/)
    expect(Object.keys(checkbox.variants.size)).toEqual(['sm', 'md', 'lg', 'xl'])
    for (const size of ['sm', 'md', 'lg', 'xl']) {
      expect(checkbox.variants.size[size]?.base, size).toMatch(/\bsize-/)
      expect(checkbox.variants.size[size]?.icon, size).toMatch(/\bsize-/)
    }
  })

  it('defines lg (--liwan-control-h-lg) and xl (--liwan-control-h-xl) heights on button, input, select and selectMenu', () => {
    type SizedRecipe = { variants: { size: Record<string, { base?: string }> } }
    for (const name of ['button', 'input', 'select', 'selectMenu']) {
      const recipe = appConfig.ui[name] as SizedRecipe
      expect(recipe.variants.size.lg?.base, `${name}.lg`).toContain('min-h-(--liwan-control-h-lg)')
      expect(recipe.variants.size.xl?.base, `${name}.xl`).toContain('min-h-(--liwan-control-h-xl)')
    }
  })

  it('defines inputNumber size variants as strings matching Nuxt UI so tailwind-variants merges without [object Object]', () => {
    const inputNumber = appConfig.ui.inputNumber as {
      slots: { base: string }
      variants: { variant: { outline: string }; size: Record<string, string> }
    }
    for (const size of ['sm', 'md', 'lg', 'xl']) {
      expect(typeof inputNumber.variants.size[size], `inputNumber.size.${size}`).toBe('string')
    }
    const stockInputNumber = tv({
      slots: { base: 'w-full rounded-md' },
      variants: { size: { sm: 'px-2.5 py-1.5', md: 'px-2.5 py-1.5', lg: 'px-3 py-2', xl: 'px-3 py-2' } },
    })
    const merged = tv({ extend: stockInputNumber, ...inputNumber })
    const expected = {
      sm: 'rounded-control',
      md: 'min-h-(--liwan-control-h)',
      lg: 'min-h-(--liwan-control-h-lg)',
      xl: 'min-h-(--liwan-control-h-xl)',
    } as const
    for (const [size, token] of Object.entries(expected)) {
      const classes = merged({ size: size as keyof typeof expected }).base()
      expect(classes, size).toContain(token)
      expect(classes, size).not.toContain('[object Object]')
    }
  })

  it('declares --liwan-control-h-lg (44px) and --liwan-control-h-xl (48px) at the 14px root in tokens.css', async () => {
    const { readFileSync } = await import('node:fs')
    const css = readFileSync(new URL('../app/assets/css/tokens.css', import.meta.url), 'utf8')
    const px = (name: string) => Number(new RegExp(`--liwan-control-h-${name}: ([\\d.]+)rem;`).exec(css)?.[1]) * 14
    expect(Math.round(px('lg'))).toBe(44)
    expect(Math.round(px('xl'))).toBe(48)
  })

  it('places .iconify inside @layer base in components.css so size-* utilities can override it', async () => {
    const { readFileSync } = await import('node:fs')
    const css = readFileSync(new URL('../app/assets/css/components.css', import.meta.url), 'utf8')
    expect(css).toMatch(/@layer base \{[\s\S]*?\.iconify,[\s\S]*?\.liwan-shell-icon \{[\s\S]*?\}[\s\S]*?\}/)
  })

  it('forces standalone-page .liwan-form to one column in layout.css', async () => {
    const { readFileSync } = await import('node:fs')
    const css = readFileSync(new URL('../app/assets/css/layout.css', import.meta.url), 'utf8')
    expect(css).toMatch(/\[data-template="standalone-page"\] \.liwan-form \{\s*grid-template-columns: minmax\(0, 1fr\);\s*\}/)
  })
})

describe('radius scale tokens', () => {
  it('defines four radius steps: card and surface 18, control 12, inner 8, tile 28%', async () => {
    const { readFileSync } = await import('node:fs')
    const css = readFileSync(new URL('../app/assets/css/tokens.css', import.meta.url), 'utf8')
    const px = (name: string) => Number(new RegExp(`--radius-${name}: ([\\d.]+)rem;`).exec(css)?.[1]) * 14
    expect(css).toContain('--radius-tile: min(28%, 18px);')
    expect(Object.fromEntries(['surface', 'card', 'control', 'inner'].map(name => [name, Math.round(px(name))])))
      .toEqual({ surface: 18, card: 18, control: 12, inner: 8 })
  })

  it('gives the squircle corner to every shape class where supported', async () => {
    const { readFileSync } = await import('node:fs')
    const css = readFileSync(new URL('../app/assets/css/components.css', import.meta.url), 'utf8')
    expect(css).toContain('@supports (corner-shape: squircle)')
    for (const selector of ['.rounded-tile', '.rounded-control', '.rounded-inner', '.liwan-app-tile']) expect(css).toContain(selector)
  })
})

describe('segmented groups', () => {
  it('are 12px groups around 8px inner segments', async () => {
    const { readFileSync } = await import('node:fs')
    const root = new URL('../app/components/shared/', import.meta.url)
    for (const file of ['data/SegmentedControl.vue']) {
      const source = readFileSync(new URL(file, root), 'utf8')
      expect(source, file).toMatch(/gap-0\.5 rounded-control/)
      expect(source, file).toContain('rounded-inner')
    }
  })
})

describe('embedded filter row', () => {
  it('keeps the 12px control radius (no pill override)', async () => {
    const { readFileSync } = await import('node:fs')
    const css = readFileSync(new URL('../app/assets/css/components.css', import.meta.url), 'utf8')
    expect(css).not.toMatch(/\[data-variant="embedded"\] \.rounded-control \{[^}]*border-radius/)
  })

  it('keeps a 14px gutter, a 16px icon and an 8px gap around leading and trailing icons', async () => {
    const { readFileSync } = await import('node:fs')
    const css = readFileSync(new URL('../app/assets/css/components.css', import.meta.url), 'utf8')
    expect(css).toContain('.rounded-control[class*="ps-"] { padding-inline-start: 38px; }')
    expect(css).toContain('.rounded-control[class*="pe-"] { padding-inline-end: 38px; }')
    expect(css).toContain('[data-slot="leadingIcon"]')
  })
})
