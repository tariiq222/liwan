import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { PEOPLE_ENDPOINT, peopleSearch } from '../usePeople'

describe('the pickers that choose a decider', () => {
  const pickers = (file: string) => readFileSync(resolve(import.meta.dirname, '../../components', file), 'utf8').match(/<SharedPersonPicker[^>]*/g) ?? []

  it('ask for the people who may decide: the process reviewers and the project sponsor', () => {
    expect(pickers('operations/ProcessForm.vue').map(tag => /\sdeciders\s/.test(tag))).toEqual([true])
    const charter = pickers('pmo/projects/ProjectCharterFields.vue')
    expect(charter.find(tag => tag.includes('id="charter-sponsor"'))).toMatch(/\sdeciders\s/)
  })

  it('ask for them as the project manager only where that manager decides completion', () => {
    const charter = pickers('pmo/projects/ProjectCharterFields.vue')
    expect(charter.find(tag => tag.includes('id="charter-manager"'))).toContain(':deciders="managerDecides"')
    const form = readFileSync(resolve(import.meta.dirname, '../../components/pmo/projects/ProjectCharterForm.vue'), 'utf8')
    expect(form).toContain(`:manager-decides="project.completion_approval === 'project_manager'"`)
  })
})

describe('peopleSearch', () => {
  it('searches /api/v1/people by default and drops an empty query', () => {
    expect(peopleSearch(PEOPLE_ENDPOINT, '')).toEqual({ key: ['people', '/api/v1/people', ''], query: { q: undefined, limit: 50 } })
    expect(peopleSearch(PEOPLE_ENDPOINT, 'sara').query).toEqual({ q: 'sara', limit: 50 })
  })

  it('asks for the people who may decide only when told to, and caches them apart', () => {
    const search = peopleSearch(PEOPLE_ENDPOINT, 'sara', true)
    expect(search.query).toEqual({ q: 'sara', limit: 50, deciders: 1 })
    expect(search.key).not.toEqual(peopleSearch(PEOPLE_ENDPOINT, 'sara').key)
    expect(peopleSearch(PEOPLE_ENDPOINT, 'sara').query.deciders).toBeUndefined()
  })

  it('keeps the results of another endpoint apart in the cache', () => {
    expect(peopleSearch('/api/v1/crm/agents', 'sara').key).not.toEqual(peopleSearch(PEOPLE_ENDPOINT, 'sara').key)
  })
})
