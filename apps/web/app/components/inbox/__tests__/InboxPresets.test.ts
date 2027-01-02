import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { renderGated } from '../../../utils/__tests__/renderGated'

const filename = new URL('../InboxPresets.vue', import.meta.url).pathname

function mountPresets() {
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'inbox-presets' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const apply = vi.fn((_key: string, options: { onSuccess: () => void }) => options.onSuccess())
  const add = vi.fn()
  const bindings = {
    _defineComponent: Vue.defineComponent, _unref: Vue.unref, ref: Vue.ref,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true), useToast: () => ({ add }), useAccess: () => ({ can: () => true }),
    useApplyInboxPreset: () => ({ mutate: apply, isPending: Vue.ref(false) }),
    useInboxTeamWritable: () => Vue.ref(true), computed: Vue.computed,
    InboxPresetKeySchema: { options: ['clinic', 'store', 'public_service'] },
  }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const state = Vue.effectScope().run(() => component.setup({}, { expose: () => {}, emit: () => {} }))
  return { state: Vue.proxyRefs(state), apply, add }
}

describe('InboxPresets', () => {
  it('shows no details until a card asks, and applying stays behind its own confirmation', () => {
    const { state, apply } = mountPresets()
    expect([state.detailed, state.asking]).toEqual([null, null])
    state.detailed = 'store'
    expect(apply).not.toHaveBeenCalled()
    state.asking = 'clinic'
    state.applyAsked()
    expect(apply).toHaveBeenCalledExactlyOnceWith('clinic', expect.any(Object))
    expect(state.asking).toBeNull()
    expect(state.detailed).toBe('store')
  })
})

const preview = {
  applied: false, teams: [{ name: 'Reception', exists: false }], tags: [], canned_replies: [], welcome: { body: '', buttons: [] },
  rules: [{ name: 'Booking', button: 'Book', team: 'Reception', tags: [], reply: '', exists: false }], away: { body: '' },
  campaigns: { stop_keywords: [], start_keywords: [], stop_reply: '', start_reply: '' }, settings: null,
}

describe('InboxPresetDetails teams', () => {
  const details = (featuresOff: string[]) => renderGated(
    { file: 'components/inbox/InboxPresetDetails.vue', props: { presetKey: 'clinic' }, data: { useInboxPresetPreview: preview }, featuresOff }, true,
  )

  it('lists the teams and the rule routing only while the team module is on', async () => {
    const on = (await details([])).html
    expect(on).toContain('inbox.settings.presets.details.teams')
    expect(on).toContain('inbox.settings.presets.details.ruleTeam')
    const off = (await details(['inbox.team'])).html
    expect(off).not.toContain('inbox.settings.presets.details.teams')
    expect(off).not.toContain('inbox.settings.presets.details.ruleTeam')
    expect(off).toContain('inbox.settings.presets.details.rules')
  })
})

describe('InboxPresetDetails automation', () => {
  const SECTIONS = ['welcome', 'rules', 'away']
  const listed = async (gated: { retained?: string[]; capabilities?: string[] }) => {
    const { html } = await renderGated({ file: 'components/inbox/InboxPresetDetails.vue', props: { presetKey: 'clinic' }, data: { useInboxPresetPreview: preview }, ...gated }, true)
    expect(html).toContain('preset-clinic-tags')
    return SECTIONS.filter(name => html.includes(`id="preset-clinic-${name}"`))
  }

  it('lists the welcome, the rules and the away message only where applying adds them', async () => {
    expect(await listed({})).toEqual(SECTIONS)
    expect(await listed({ retained: ['inbox.automation'] })).toEqual([])
    // The server adds them for who manages the automation only.
    expect(await listed({ capabilities: ['inbox.settings.manage'] })).toEqual([])
  })
})

describe('InboxPresets teams wording', () => {
  const words = async (retained: string[]) => {
    const screen = await renderGated({ file: 'components/inbox/InboxPresets.vue', retained }, true)
    return `${screen.child('SharedRecordSection')[0]!.attrs.description} ${screen.html}`
  }

  it('speaks of teams only while the team module is writable', async () => {
    const on = await words([])
    expect(on).toContain('inbox.settings.presets.hintTeams')
    expect(on).toContain('inbox.settings.presets.clinic.teams')
    const off = await words(['inbox.team'])
    expect(off).toContain('inbox.settings.presets.hint')
    expect(off).not.toContain('Teams')
    expect(off).not.toContain('.teams')
  })
})
