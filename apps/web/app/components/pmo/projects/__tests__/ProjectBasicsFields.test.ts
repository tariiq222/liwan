import { resolve } from 'node:path'
import { ref } from 'vue'
import { describe, expect, it } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
const filename=resolve(import.meta.dirname,'../ProjectBasicsFields.vue')
const modules={'@/composables/settings/useApprovalSettingsLock':{useApprovalSettingsLock:()=>({locked:ref(false),reason:ref(undefined)})}}
const draft={name:'Alpha',description:'Brief',objectives:[{goal:'First goal',metric:'count',target:'20'},{goal:'Second goal',metric:'',target:''}],success_criteria:'20 in one month',user_id:7,date_start:null,date_end:null}
describe('core project fields',()=>{
 it('renders all objective rows without a governance dependency',async()=>{
  const html=await renderShared(filename,{modelValue:draft},{},{modules,globals:{useHydrated:()=>({value:true})}})
  expect(html).toContain('project-objective-0');expect(html).toContain('project-objective-1');expect(html).toContain('project-success-criteria')
 })
 it('exposes an AI-prefilled start date for review',async()=>{
  const html=await renderShared(filename,{modelValue:{...draft,date_start:'2030-02-01',date_end:'2030-03-01'}},{},{modules})
  expect(html).toContain('project-create-start-date');expect(html).toContain('2030-02-01')
 })
 it('shows a company-required end date without opening optional details',async()=>{
  const html=await renderShared(filename,{modelValue:draft,requireEndDate:true},{},{modules})
  expect(html).toContain('project-create-end-date')
 })
 it('separates basics (with manager and dates) from goals when activeStep is provided',async()=>{
  const basicsHtml=await renderShared(filename,{modelValue:draft,activeStep:'basics'},{},{modules,globals:{useHydrated:()=>({value:true})}})
  const basicsTag=basicsHtml.match(/<div[^>]*data-testid="project-basics-step-basics"[^>]*>/)?.[0] ?? ''
  const goalsTagOnBasics=basicsHtml.match(/<div[^>]*data-testid="project-basics-step-goals"[^>]*>/)?.[0] ?? ''
  expect(basicsTag).not.toContain('display:none')
  expect(goalsTagOnBasics).toContain('display:none')
  expect(basicsHtml).toContain('project-create-manager')
  expect(basicsHtml).toContain('project-create-start-date')
  expect(basicsHtml).toContain('project-create-end-date')

  const goalsHtml=await renderShared(filename,{modelValue:draft,activeStep:'goals'},{},{modules,globals:{useHydrated:()=>({value:true})}})
  const basicsTagOnGoals=goalsHtml.match(/<div[^>]*data-testid="project-basics-step-basics"[^>]*>/)?.[0] ?? ''
  const goalsTag=goalsHtml.match(/<div[^>]*data-testid="project-basics-step-goals"[^>]*>/)?.[0] ?? ''
  expect(basicsTagOnGoals).toContain('display:none')
  expect(goalsTag).not.toContain('display:none')
 })
})
