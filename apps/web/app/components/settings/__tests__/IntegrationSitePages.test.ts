import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../composables/useApi'
import { companySite, pausedSite, SITE_KEY_VALUE, siteComponents } from '../../../../stories/settings/integrationFixtures'
import { messages, mountSitePage, settle, siteServer, unmountAll } from './siteHarness'

const said = (key: string) => messages[`integrations.sites.${key}`]!
const LEAD_SWITCH = 'integration-site-component-switch-crm.lead_form'
const LEAD_SAVE = 'integration-site-component-save-crm.lead_form'
const READER = ['integrations.read']
const FORM_NAME = 'integration-site-value-crm_form_ids.name'
const ADD_FORM = 'integration-site-row-add-crm_form_ids'
const times = (text: string, part: string) => text.split(part).length - 1

afterEach(() => {
  unmountAll()
  vi.unstubAllGlobals()
})

describe('the draft of a website page while the website changes elsewhere', () => {
  it('keeps the revision a dirty draft was made from, so the other admin is not overwritten', async () => {
    const page = await mountSitePage('[id]')
    await page.type('integration-site-name', 'موقعنا')
    page.server.elsewhere({ key: { ...companySite.key, allowed_origins: ['https://new.example.com'] } })
    await page.refocus()
    await page.click('integration-site-save')
    expect(page.server.writes.at(-1)!.body).toEqual({ revision: companySite.revision, name: 'موقعنا' })
    expect(page.server.site.key.allowed_origins).toEqual(['https://new.example.com'])
    expect(page.server.site.name).toBe(companySite.name)
    expect(page.text()).toContain(said('errors.conflict'))
    // What was typed stays until the current values are asked for.
    expect(page.value('integration-site-name')).toBe('موقعنا')
    await page.click('integration-site-reload')
    expect(page.value('integration-site-name')).toBe(companySite.name)
    expect(page.value('integration-site-origins')).toBe('https://new.example.com')
    expect(page.text()).not.toContain(said('errors.conflict'))
    expect(page.dirty()).toBe(false)
  })

  it('moves a clean draft to the new record, and the next save is accepted', async () => {
    const page = await mountSitePage('[id]')
    page.server.elsewhere({ visitor_limit_per_minute: 9 })
    await page.refocus()
    expect(page.value('integration-site-visitor-limit')).toBe('9')
    expect(page.dirty()).toBe(false)
    await page.type('integration-site-name', 'موقعنا')
    await page.click('integration-site-save')
    expect(page.server.site).toMatchObject({ name: 'موقعنا', visitor_limit_per_minute: 9 })
    expect(page.text()).not.toContain(said('errors.conflict'))
  })

  it('keeps the old revision of a touched component too', async () => {
    const page = await mountSitePage('[id]')
    await page.type(LEAD_SWITCH, false)
    page.server.elsewhere({ name: 'اسم آخر' })
    await page.refocus()
    await page.click(LEAD_SAVE)
    expect(page.server.writes.at(-1)!.body).toEqual({ revision: companySite.revision, enabled: false })
    expect(page.server.site.components[0]!.enabled).toBe(true)
    expect(page.text()).toContain(said('errors.conflict'))
    expect(page.value(LEAD_SWITCH)).toBe(false)
    await page.click('integration-site-reload')
    expect(page.value(LEAD_SWITCH)).toBe(true)
  })

  it('stays on the old record of a dirty draft when the website is switched off from a newer one', async () => {
    const page = await mountSitePage('[id]')
    await page.type('integration-site-name', 'موقعنا')
    page.server.elsewhere({ key: { ...companySite.key, allowed_origins: ['https://new.example.com'] } })
    await page.refocus()
    await page.click('integration-site-disable')
    expect(page.server.site.active).toBe(false)
    await page.click('integration-site-save')
    expect(page.server.writes.at(-1)!.body).toEqual({ revision: companySite.revision, name: 'موقعنا' })
    expect(page.text()).toContain(said('errors.conflict'))
    expect(page.server.site.key.allowed_origins).toEqual(['https://new.example.com'])
  })

  it('keeps saying that the website changed after the edit is undone, until the new values are there', async () => {
    const page = await mountSitePage('[id]')
    await page.type('integration-site-name', 'موقعنا')
    page.server.elsewhere({ visitor_limit_per_minute: 9 })
    await page.click('integration-site-save')
    await page.type('integration-site-name', companySite.name)
    expect(page.dirty()).toBe(false)
    expect(page.text()).toContain(said('errors.conflict'))
    await page.refocus()
    expect(page.value('integration-site-visitor-limit')).toBe('9')
    expect(page.text()).not.toContain(said('errors.conflict'))
  })

  it('says that the current values did not load, and keeps the draft for another try', async () => {
    const page = await mountSitePage('[id]')
    await page.type('integration-site-name', 'موقعنا')
    page.server.elsewhere({ visitor_limit_per_minute: 9 })
    await page.click('integration-site-save')
    page.server.refuseRead = { [`/sites/${companySite.id}`]: new ApiError(500, 'server_error', 'x') }
    await page.click('integration-site-reload')
    expect(page.text()).toContain(said('errors.reloadFailed'))
    expect(page.value('integration-site-name')).toBe('موقعنا')
    page.server.refuseRead = {}
    await page.click('integration-site-reload')
    expect(page.text()).not.toContain(said('errors.reloadFailed'))
    expect(page.value('integration-site-visitor-limit')).toBe('9')
  })

  it('takes one write at a time, so its own two saves never meet as a conflict', async () => {
    const page = await mountSitePage('[id]')
    await page.type('integration-site-name', 'موقعنا')
    await page.type(LEAD_SWITCH, false)
    for (const [first, second] of [[LEAD_SAVE, 'integration-site-save'], ['integration-site-save', LEAD_SAVE]] as const) {
      let release = () => {}
      page.server.held = new Promise((done) => { release = done })
      const sent = page.server.writes.length
      const saving = page.click(first)
      await settle()
      expect(page.node(second)!.props.disabled, second).toBe(true)
      await page.click(second)
      expect(page.server.writes, second).toHaveLength(sent + 1)
      release()
      await saving
      page.server.held = null
      await settle()
      if (first === LEAD_SAVE) {
        await page.type(LEAD_SWITCH, true)
        expect(page.node(second)!.props.disabled).toBe(false)
      }
    }
    await page.click(LEAD_SAVE)
    expect(page.server.site).toMatchObject({ name: 'موقعنا', components: [{ enabled: true }] })
    expect(page.text()).not.toContain(said('errors.conflict'))
  })

  it('does not take the own writes of the page for a change elsewhere', async () => {
    const page = await mountSitePage('[id]')
    await page.type('integration-site-name', 'موقعنا')
    await page.click('integration-site-disable')
    await page.type(LEAD_SWITCH, false)
    await page.click(LEAD_SAVE)
    await page.click('integration-site-save')
    expect(page.server.site).toMatchObject({ name: 'موقعنا', active: false, components: [{ enabled: false }] })
    expect(page.text()).not.toContain(said('errors.conflict'))
    expect(page.dirty()).toBe(false)
  })

  it('drops the draft of a deleted website and leaves the page', async () => {
    const page = await mountSitePage('[id]')
    await page.type(LEAD_SWITCH, false)
    await page.click('integration-site-delete')
    await page.click('inline-confirm-action')
    expect(page.visited).toEqual(['/settings/integrations'])
    expect(page.dirty()).toBe(false)
    expect(page.queryClient.getQueryData(['integrations', 'sites', companySite.id])).toBeUndefined()
  })
})

describe('a refused write on a website page', () => {
  it('reads a changed company as what it is, and keeps the draft', async () => {
    const page = await mountSitePage('[id]')
    await page.type(LEAD_SWITCH, false)
    page.server.refuseWrite = new ApiError(409, 'request_context_changed', 'تغيّرت الشركة')
    await page.click(LEAD_SAVE)
    expect(page.text()).toContain('تغيّرت الشركة')
    expect(page.text()).not.toContain(said('errors.conflict'))
    expect(page.value(LEAD_SWITCH)).toBe(false)
    await page.type('integration-site-name', 'موقعنا')
    page.server.refuseWrite = new ApiError(409, 'request_context_changed', 'تغيّرت الشركة')
    await page.click('integration-site-save')
    expect(page.text()).not.toContain(said('errors.conflict'))
    expect(page.value('integration-site-name')).toBe('موقعنا')
  })

  it('shows the words of the server for a refused component, and says the form name rule beforehand', async () => {
    const page = await mountSitePage('[id]')
    expect(page.text()).toContain(said('componentHint.crm.lead_form.crm_form_ids.name'))
    page.server.refuseWrite = new ApiError(422, 'invalid', 'اسم النموذج من 1 إلى 32 حرفًا')
    await page.click(LEAD_SAVE)
    expect(page.text()).toContain('اسم النموذج من 1 إلى 32 حرفًا')
    expect(page.text()).not.toContain(messages['integrations.errors.invalid'])
  })

  it('asks for the visitor check account before a component that takes data from visitors is sent', async () => {
    const page = await mountSitePage('[id]', { server: siteServer({ ...companySite, human_check_connection: null }) })
    await page.click(LEAD_SAVE)
    expect(page.server.writes).toEqual([])
    expect(page.text()).toContain(said('errors.connectionRequired'))
  })

  it('refuses a repeated form name before it is sent, and leaves the names that differ', async () => {
    const page = await mountSitePage('[id]')
    await page.click(ADD_FORM)
    await page.type('integration-site-value-crm_form_ids.intake_id', 5, 1)
    await page.type(FORM_NAME, ' default ', 1)
    await page.click(LEAD_SAVE)
    expect(page.server.writes).toEqual([])
    expect(page.text()).toContain(said('errors.nameRepeated'))
    await page.type(FORM_NAME, 'contact', 1)
    await page.click(LEAD_SAVE)
    expect(page.server.writes).toHaveLength(1)
    expect(page.text()).not.toContain(said('errors.nameRepeated'))
  })

  it('keeps the visitor check account of a website whose lead form is on', async () => {
    const page = await mountSitePage('[id]')
    await page.type('integration-site-connection', 0)
    await page.click('integration-site-save')
    expect(page.server.writes).toEqual([])
    expect(page.text()).toContain(said('errors.connectionInUse'))
  })

  it('speaks of the website, not of an account, when a write no longer finds it', async () => {
    const page = await mountSitePage('[id]')
    page.server.refuseWrite = new ApiError(404, 'not_found', 'x')
    await page.click('integration-site-disable')
    expect(page.text()).toContain(said('errors.notFound'))
    page.server.refuseWrite = new ApiError(404, 'not_found', 'x')
    await page.click(LEAD_SAVE)
    expect(page.text()).toContain(said('errors.componentNotFound'))
    expect(page.text()).not.toContain(messages['integrations.errors.notFound'])
  })

  it('says the rule and the failed choices of a column once, however many rows there are', async () => {
    const server = siteServer()
    server.refuseRead = { '/site-components/crm.lead_form/options': new ApiError(500, 'server_error', 'x') }
    const page = await mountSitePage('[id]', { server })
    await page.click(ADD_FORM)
    const failed = said('components.optionsFailed').replace('{name}', said('component.crm.lead_form.intake'))
    expect(times(page.text(), said('componentHint.crm.lead_form.crm_form_ids.name'))).toBe(1)
    expect(times(page.text(), failed)).toBe(1)
    server.refuseRead = {}
    await page.click('integration-site-options-retry-crm_form_ids.intake_id')
    expect(page.text()).not.toContain(failed)
    expect(page.node('integration-site-value-crm_form_ids.intake_id')!.props.items).toContainEqual({ value: 5, label: 'نموذج صفحة الهبوط' })
  })
})

describe('the one-time key value', () => {
  it('is gone once the website page closes', async () => {
    const page = await mountSitePage('[id]')
    await page.click('integration-site-rotate')
    await page.click('inline-confirm-action')
    expect(page.text()).toContain(SITE_KEY_VALUE)
    page.unmount()
    const again = await mountSitePage('[id]', { server: page.server, queryClient: page.queryClient })
    expect(again.text()).toContain(said('record.rotate'))
    expect(again.text()).not.toContain(SITE_KEY_VALUE)
  })

  it('is gone once the create panel closes', async () => {
    const page = await mountSitePage('new')
    await page.type('integration-site-name', 'موقع')
    await page.type('integration-site-origins', 'https://www.example.com')
    await page.submit()
    expect(page.text()).toContain(SITE_KEY_VALUE)
    page.unmount()
    const again = await mountSitePage('new', { server: page.server, queryClient: page.queryClient })
    expect(again.node('integration-site-form')).toBeTruthy()
    expect(again.text()).not.toContain(SITE_KEY_VALUE)
  })
})

describe('who may do what on the website pages', () => {
  it('locks everything for a reader and offers no action', async () => {
    const page = await mountSitePage('[id]', { capabilities: READER })
    for (const id of ['integration-site-name', 'integration-site-origins', 'integration-site-connection', LEAD_SWITCH]) expect(page.node(id)!.props.disabled, id).toBe(true)
    for (const id of ['integration-site-save', 'integration-site-disable', 'integration-site-rotate', 'integration-site-delete', LEAD_SAVE]) expect(page.node(id), id).toBeUndefined()
  })

  it('names the account of a website whose connection has no label', async () => {
    const page = await mountSitePage('[id]', { capabilities: READER, server: siteServer({ ...companySite, human_check_connection: { id: 5, label: '', site_key: '0x4AAAkey' } }) })
    expect(page.node('integration-site-connection')!.props.items).toContainEqual({ value: 5, label: '0x4AAAkey' })
  })

  it('locks a component whose application the viewer may not manage, and leaves the website open', async () => {
    const server = siteServer()
    server.definitions = { ...siteComponents, items: siteComponents.items.map(item => ({ ...item, can_manage: false })) }
    const page = await mountSitePage('[id]', { server })
    expect(page.node(LEAD_SWITCH)!.props.disabled).toBe(true)
    expect(page.node(LEAD_SAVE)).toBeUndefined()
    expect(page.text()).toContain(said('components.locked'))
    expect(page.node('integration-site-name')!.props.disabled).toBe(false)
  })

  it('shows the forbidden state without the capability of the page', async () => {
    const record = await mountSitePage('[id]', { capabilities: [] })
    expect(record.has('forbidden-state')).toBe(true)
    expect(record.node('integration-site-record')).toBeUndefined()
    const create = await mountSitePage('new', { capabilities: READER })
    expect(create.has('forbidden-state')).toBe(true)
    expect(create.node('integration-site-form')).toBeUndefined()
  })

  it('shows the missing record state, under a title, for an address without a valid number', async () => {
    for (const id of ['abc', '0']) {
      const page = await mountSitePage('[id]', { id })
      expect(page.has('not-found-state'), id).toBe(true)
      expect(page.heading(), id).toBe(said('title'))
    }
  })

  it('shows that websites are outside the plan while the feature is off', async () => {
    const record = await mountSitePage('[id]', { featuresOff: ['integrations.sites'] })
    expect(record.text()).toContain('not_in_plan')
    expect(record.text()).toContain(said('featureName'))
    expect(record.node('integration-site-record')).toBeUndefined()
    const create = await mountSitePage('new', { featuresOff: ['integrations.sites'] })
    expect(create.text()).toContain('not_in_plan')
    expect(create.node('integration-site-form')).toBeUndefined()
  })

  it('opens a website kept for reading only, and no create form, while the feature is off', async () => {
    const record = await mountSitePage('[id]', { retained: ['integrations.sites'], server: siteServer({ ...pausedSite, components: companySite.components }) })
    expect(record.node('integration-site-name')!.props.disabled).toBe(true)
    expect(record.node('integration-site-save')).toBeUndefined()
    expect(record.text()).toContain(said('record.keptForReading'))
    const create = await mountSitePage('new', { retained: ['integrations.sites'] })
    expect(create.text()).toContain('not_in_plan')
    expect(create.node('integration-site-form')).toBeUndefined()
  })
})
