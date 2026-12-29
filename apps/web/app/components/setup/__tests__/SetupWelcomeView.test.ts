import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { SETUP_STEP_KEYS } from '@liwan/contracts'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import ar from '../../../../i18n/locales/ar/setup.json'
import en from '../../../../i18n/locales/en/setup.json'
import { SETUP_STEP_ICONS } from '../../../composables/setup/setupSteps'

const file = resolve(import.meta.dirname, '../SetupWelcomeView.vue')
const SharedBrandWordmark = Vue.defineComponent({ setup: () => () => Vue.h('span', 'LiwanOS') })

async function render(translations: typeof ar | typeof en) {
  const setup = translations.setup
  const messages = {
    'setup.title': setup.title,
    ...Object.fromEntries(Object.entries(setup.welcome).map(([key, value]) => [`setup.welcome.${key}`, value])),
    ...Object.fromEntries(SETUP_STEP_KEYS.flatMap(key => [
      [`setup.steps.${key}.title`, setup.steps[key].title],
      [`setup.steps.${key}.purpose`, setup.steps[key].purpose],
    ])),
  }
  return renderShared(file, { companyName: 'Example company' }, {}, {
    messages,
    stubs: { SharedBrandWordmark },
    modules: {
      '@liwan/contracts': { SETUP_STEP_KEYS },
      '@/composables/setup/setupSteps': { SETUP_STEP_ICONS },
    },
  })
}

describe('SetupWelcomeView ordinary workspace', () => {
  it.each([['Arabic', ar], ['English', en]] as const)('leaves non-demo welcome unchanged in %s', async (_locale, translations) => {
    const html = await render(translations)
    expect(html).not.toContain('setup-demo-notice')
    expect(html).not.toContain('role="alert"')
    expect(html).toContain(translations.setup.welcome.subtitle)
    expect((html.match(/<li /g) ?? [])).toHaveLength(7)
  })
})
