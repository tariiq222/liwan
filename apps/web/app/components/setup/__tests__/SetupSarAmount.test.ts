import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as commercialUtils from '@liwan/commercial-ui/app/utils/commercial'

const file = resolve(import.meta.dirname, '../SetupSarAmount.vue')

async function render(props: {
  minor: number
  currency?: string
  exponent?: number
  showDecimals?: 'auto' | 'always'
  period?: string
}, locale = 'ar') {
  return renderShared(file, props, {}, {
    stubs: DEFAULT_STUBS,
    globals: {
      useI18n: () => ({ locale: Vue.ref(locale) }),
    },
    modules: {
      '@liwan/commercial-ui/app/utils/commercial': commercialUtils,
    },
  })
}

describe('SetupSarAmount', () => {
  it('renders the official Saudi Riyal SVG to the left of the numeral inside an aria-hidden LTR span with a sibling sr-only text', async () => {
    const html = await render({ minor: 14900, currency: 'SAR', exponent: 2 }, 'en')
    expect(html).not.toContain('aria-label=')
    expect(html).toContain('data-testid="setup-sar-visual"')
    expect(html).toMatch(/<span[^>]*dir="ltr"[^>]*aria-hidden="true"[^>]*data-testid="setup-sar-visual"|<span[^>]*aria-hidden="true"[^>]*dir="ltr"[^>]*data-testid="setup-sar-visual"/)
    expect(html).toContain('data-testid="setup-sar-symbol"')
    expect(html).toContain('data-testid="setup-sar-number"')
    expect(html).toContain('>149<')
    expect(html.indexOf('data-testid="setup-sar-symbol"')).toBeLessThan(html.indexOf('data-testid="setup-sar-number"'))
    expect(html).toMatch(/class="sr-only"[^>]*data-testid="setup-sar-sr"[^>]*>[^<]*SAR[^<]*149\.00/)
  })

  it('keeps decimals when the amount has fractional halalas or showDecimals is always', async () => {
    const fractional = await render({ minor: 14950, currency: 'SAR', exponent: 2 })
    expect(fractional).toContain('>149.50<')

    const forced = await render({ minor: 14900, currency: 'SAR', exponent: 2, showDecimals: 'always' })
    expect(forced).toContain('>149.00<')
  })

  it('renders zero and an optional period label in both visual and sr-only spans', async () => {
    const html = await render({ minor: 0, currency: 'SAR', exponent: 2, period: '/ شهريًا' }, 'ar')
    expect(html).toContain('>0<')
    expect(html).toContain('/ شهريًا')
    expect(html).toMatch(/class="sr-only"[^>]*data-testid="setup-sar-sr"[^>]*>[^<]*\/ شهريًا</)
  })

  it('falls back to Intl currency formatting without SAR SVG for non-SAR currencies', async () => {
    const html = await render({ minor: 2500, currency: 'USD', exponent: 2 }, 'en')
    expect(html).not.toContain('data-testid="setup-sar-symbol"')
    expect(html).toContain('data-testid="setup-sar-fallback"')
    expect(html).toContain('25.00')
    expect(html).toMatch(/class="sr-only"[^>]*data-testid="setup-sar-sr"[^>]*>[^<]*25\.00/)
  })
})
