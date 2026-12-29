import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Guard for the top bar's one icon-button style (owner-approved reorganisation): every tool is the same tile as the sidebar core-apps row
// with no background at rest and a light fill on hover; the tools share one soft capsule (the mock's top-bar treatment).
const css = resolve(import.meta.dirname, '..')
const strip = (source: string) => source.replace(/\/\*[\s\S]*?\*\//g, '')
const shell = strip(readFileSync(resolve(css, 'shell.css'), 'utf8'))
const rule = (selector: string) => shell.match(new RegExp(`(?:^|\\})\\s*${selector.replace(/[.[\]"=():-]/g, '\\$&')}\\s*\\{([^}]*)\\}`))?.[1] ?? ''

describe('top bar icon buttons', () => {
  it('sit in one soft capsule: no border or fill at rest, ink icon, solid ink while their panel is open', () => {
    const tool = rule('.liwan-tool')
    expect(tool).toMatch(/border: 0;/)
    expect(tool).toMatch(/background: transparent;/)
    expect(tool).toMatch(/color: var\(--liwan-ink\);/)
    expect(shell).toContain('.liwan-tool[data-open="true"] { background: var(--liwan-ink); color: var(--liwan-on-ink); }')
    expect(shell).toContain('.liwan-tool:focus-visible { outline: 2px solid var(--ring);')
  })

  it('share one bordered capsule with the same height as the other bar controls', () => {
    const tools = rule('.liwan-tools')
    expect(tools).toMatch(/height: var\(--liwan-bar-tile\);/)
    expect(tools).toMatch(/background: var\(--ui-bg\);/)
    expect(tools).toMatch(/border: 1px solid var\(--ui-border\);/)
    expect(shell).not.toContain('data-variant="outline"')
    expect(shell).not.toContain('.liwan-app-grid')
    expect(shell).not.toContain('.liwan-app-switcher')
  })

  it('have no divider between the groups', () => {
    expect(shell).not.toContain('liwan-shell-divider')
  })
})

describe('top bar corner radius', () => {
  it('is one token shared by the capsule, the AI tile, the search field and the user chip', () => {
    for (const selector of ['.liwan-tools', '.liwan-user', '.liwan-ai-button']) expect(rule(selector), selector).toMatch(/border-radius: var\(--liwan-bar-radius\);/)
    expect(shell).toMatch(/\.liwan-shell-header \.liwan-search-trigger \{[^}]*border-radius: var\(--liwan-bar-radius\);/)
  })

  it('states the same plain round corner shape on all four rendered controls', () => {
    expect(shell).toContain('.liwan-tools, .liwan-ai-button, .liwan-user, .liwan-shell-header .liwan-search-trigger { border-radius: var(--liwan-bar-radius); corner-shape: round; }')
  })

  it('keeps all four out of the squircle list', () => {
    const components = strip(readFileSync(resolve(css, 'components.css'), 'utf8'))
    const squircle = components.match(/@supports \(corner-shape: squircle\) \{([\s\S]*?)\{ corner-shape: squircle; \}/)?.[1] ?? ''
    for (const selector of ['.liwan-tools', '.liwan-ai-button', '.liwan-user', '.liwan-shell-header .liwan-search-trigger,', '.liwan-shell-header .liwan-search-trigger\n']) expect(squircle, selector).not.toContain(selector)
    expect(squircle).not.toMatch(/\.liwan-user(?![\w-])/)
    expect(squircle).not.toMatch(/\.liwan-ai-button/)
  })
})

describe('top bar user button', () => {
  it('is the same bordered capsule as the tools, the same height, tinted on hover and while its menu is open', () => {
    const user = rule('.liwan-user')
    expect(user).toMatch(/height: var\(--liwan-bar-tile\);/)
    expect(user).toMatch(/border: 1px solid var\(--ui-border\);/)
    expect(user).toMatch(/background: var\(--ui-bg\);/)
    expect(shell).toContain('.liwan-user:hover, .liwan-user[data-state="open"] { background: var(--ui-bg-muted); }')
  })

  it('keeps the avatar alone below 900px', () => {
    expect(shell).toMatch(/@media \(max-width: 899px\) \{[^@]*\.liwan-user :is\(\[data-slot="copy"\], \[data-slot="chevron"\]\) \{ display: none; \}/)
  })
})

describe('top bar assistant button', () => {
  it('keeps its label down to 900px and is not shown on a phone', () => {
    expect(shell).toMatch(/@media \(max-width: 899px\) \{[^@]*\.liwan-ai-button \[data-slot="label"\] \{ display: none; \}/)
    expect(shell).toMatch(/@media \(max-width: 767px\) \{\s*\.liwan-ai-button \{ display: none; \}/)
    expect(shell).not.toContain('1379px')
  })
})

describe('top bar call chip trigger', () => {
  it('is the notifications capsule twin: the bar height, the same hairline, surface and radius', () => {
    const chip = rule('.liwan-call-chip')
    expect(chip).toMatch(/height: var\(--liwan-bar-tile\);/)
    const idle = rule('.liwan-call-chip[data-phase="idle"] .liwan-call-trigger')
    expect(idle).toMatch(/border: 1px solid var\(--ui-border\);/)
    expect(idle).toMatch(/background: var\(--ui-bg\);/)
    expect(idle).toMatch(/min-inline-size: var\(--liwan-bar-tile\);/)
    expect(shell).toMatch(/@media \(width < 900px\) \{\s*\.liwan-call-label \{ display: none; \}/)
    expect(rule('.liwan-call-trigger')).toMatch(/border-radius: var\(--liwan-bar-radius\);/)
  })
})

describe('top bar on a phone', () => {
  const phone = [...shell.matchAll(/@media \(max-width: 767px\) \{([\s\S]*?)\n\}/g)].map(match => match[1]).join('\n')

  it('makes every control one 44px framed tile', () => {
    expect(phone).toContain('.liwan-shell { --liwan-bar-tile: 44px; }')
    expect(phone).toMatch(/\.liwan-shell-header \.liwan-search-trigger \{[^}]*width: var\(--liwan-bar-tile\);[^}]*background: var\(--ui-bg\);/)
    expect(phone).toMatch(/\.liwan-tool \{[^}]*width: var\(--liwan-bar-tile\);[^}]*height: var\(--liwan-bar-tile\);[^}]*border: 1px solid var\(--ui-border\);[^}]*border-radius: var\(--liwan-bar-radius\);/)
    expect(phone).toMatch(/\.liwan-user \{[^}]*width: var\(--liwan-bar-tile\);/)
    expect(phone).toContain('.liwan-tools { display: contents; }')
  })

  it('hides the search label from sight only, so it still names the icon button', () => {
    const label = phone.match(/\.liwan-shell-header \.liwan-search-trigger-label \{([^}]*)\}/)?.[1] ?? ''
    for (const declaration of ['position: absolute;', 'width: 1px;', 'height: 1px;', 'overflow: hidden;', 'clip-path: inset(50%);']) expect(label).toContain(declaration)
    expect(label).not.toMatch(/display: none|visibility: hidden/)
    expect(shell).not.toMatch(/\.liwan-search-trigger-label[^{}]*\{[^}]*(display: none|visibility: hidden)/)
    expect(phone).toContain('.liwan-shell-header .liwan-search-trigger kbd { display: none; }')
  })

  it('gives search, call chip and notifications one icon size', () => {
    expect(phone).toMatch(/\.liwan-shell-header \{ --liwan-bar-icon: 20px;/)
    for (const selector of ['.liwan-shell-header .liwan-search-trigger .iconify', '.liwan-tool .iconify', '.liwan-call-trigger .iconify']) {
      expect(rule(selector), selector).toMatch(/width: var\(--liwan-bar-icon\);/)
    }
  })
})

describe('top bar user presence dot', () => {
  it('sits on the avatar rim at the bottom inline-end corner, clear of the initial, with a surface ring', () => {
    const dot = rule('.liwan-user [data-slot="status"]')
    expect(dot).toMatch(/inset-inline-end: -2px;/)
    expect(dot).toMatch(/inset-block-end: -2px;/)
    expect(dot).toMatch(/box-shadow: 0 0 0 2px var\(--ui-bg\);/)
  })

  it('keeps the caption at 12px or more', () => {
    expect(rule('.liwan-user [data-slot="caption"]')).toMatch(/font-size: max\(var\(--text-xs\), 12px\);/)
  })
})

describe('slide-over panel anchoring', () => {
  it('hangs from its trigger through one custom property, with the 28px edge as the fallback', () => {
    expect(rule('.liwan-slideover')).toMatch(/inset-inline-end: var\(--liwan-slideover-end, 28px\);/)
  })
})

describe('command palette list', () => {
  it('fades at its bottom edge only while more rows follow', () => {
    expect(shell).toContain('.liwan-search-dialog [data-slot="viewport"][data-more="true"] { mask-image: linear-gradient(to bottom, currentColor calc(100% - var(--liwan-gap-card) / 2), transparent); }')
  })
})

describe('slide-over header controls', () => {
  it('pairs the secondary text button with a visible control-sized close target', () => {
    const all = rule('.liwan-slideover-all')
    expect(all).toContain('margin-inline-start: auto;')
    expect(all).toContain('min-block-size: var(--liwan-control-h);')
    expect(all).toContain('text-decoration: underline;')
    const close = rule('.liwan-slideover-close')
    expect(close).toContain('inline-size: var(--liwan-control-h);')
    expect(close).toContain('block-size: var(--liwan-control-h);')
    expect(close).toContain('background: var(--ui-bg-muted);')
  })
})

describe('collapsed sidebar flyout marker', () => {
  const rail = [...shell.matchAll(/@media \(min-width: 768px\) and \(max-width: 1099px\) \{([\s\S]*?)\n\}/g)].map(match => match[1]).join('\n')

  it('centres the branch marker beside the icon instead of pinning it to the bottom corner', () => {
    const marker = rail.match(/\.liwan-sidebar\[data-surface="sidebar"\] \.liwan-side-marker \{([^}]*)\}/)?.[1] ?? ''
    expect(marker).toContain('inset-block-start: 50%;')
    expect(marker).toContain('translate: 0 -50%;')
    expect(marker).toContain('inset-inline-end: -11px;')
    expect(marker).not.toContain('inset-block-end: 1px;')
    expect(rail).toContain('.liwan-sidebar[data-surface="sidebar"] .liwan-side-row[data-active="true"] .liwan-side-marker { color: currentColor; }')
  })

  it('keeps the marker inside the 44px touch target on coarse pointers', () => {
    expect(shell).toMatch(/@media \(pointer: coarse\) and \(min-width: 768px\) and \(max-width: 1099px\) \{\s*\.liwan-sidebar\[data-surface="sidebar"\] \.liwan-side-marker \{ inset-inline-end: 2px; \}\s*\}/)
  })
})
