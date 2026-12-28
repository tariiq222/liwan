import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { saveErrorMessage } from '../../../../utils/formFeedback'
import { ApiError } from '../../../../composables/useApi'
import { mayFinalizeCreate, projectBasicsFromAi } from '../../../../utils/aiDraft'

function load({ failure = null as unknown, draft = null as any, requiredEnd = false, hydrated = true, managerId = 7 as number | null, supportLocked = false, activeStep = undefined as 'basics' | 'goals' | undefined } = {}) {
 const filename = resolve(import.meta.dirname, '../ProjectCreateForm.vue')
 const script = compileScript(parse(readFileSync(filename,'utf8'),{filename}).descriptor,{id:'create'}).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm,'').replace('export default','return')
 const code = ts.transpileModule(script,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.None}}).outputText
 const mutate = vi.fn(async (_body:any) => {if(failure) throw failure; return {id:42}})
 const bindings = { useApprovalSettingsLock:()=>({locked:Vue.ref(supportLocked),reason:Vue.ref(undefined)}), _defineComponent:Vue.defineComponent, ref:Vue.ref, computed:Vue.computed, watch:Vue.watch, nextTick:Vue.nextTick,
 useI18n:()=>({t:(k:string)=>k}), useRoute:()=>({query:draft?{aiDraft:'draft'}:{}}), useHydrated:()=>Vue.ref(hydrated), useMe:()=>({me:Vue.ref({id:7,name:'Mona'})}),
 useProjectCreateDefaults:()=>({data:Vue.ref({default_manager_id:managerId,default_completion_approval:managerId?'none':'project_manager',require_manager_on_create:true,require_end_date_on_create:requiredEnd}),isPending:Vue.ref(false),isError:Vue.ref(false),isFetching:Vue.ref(false),refetch:vi.fn()}),
 useCreateProject:()=>({mutateAsync:mutate,isPending:Vue.ref(false)}),readAiDraft:()=>draft,parsePositiveId:()=>null,mayFinalizeCreate,projectBasicsFromAi,saveErrorMessage,ProjectBasicsFields:{},ProjectCopyForm:{},
 }
 const component = new Function(...Object.keys(bindings),code)(...Object.values(bindings)); const emit = vi.fn(); const exposed: Record<string, unknown> = {}; const props = Vue.reactive({ activeStep }); const scope = Vue.effectScope()
 const state = scope.run(()=>component.setup(props, {emit,expose:(v?: Record<string, unknown>)=>{ if (v) Object.assign(exposed, v) }}))
 return {state,props,exposed,mutate,emit,stop:()=>scope.stop()}
}
describe('simple project creation',()=>{
 it('sends no manager and requires none from a locked support account',async()=>{
  const v=load({supportLocked:true});expect(v.state.draft.value.user_id).toBeNull();v.state.draft.value.name='Alpha';await v.state.submit()
  expect(v.mutate).toHaveBeenCalledTimes(1);expect(v.mutate.mock.calls[0]![0]).not.toHaveProperty('user_id');v.stop()
 })
 it('creates once with core objectives and emits the project without a charter transition', async()=>{
  const v=load(); expect(typeof v.state.submit).toBe('function')
  v.state.draft.value.name='  Alpha '; v.state.draft.value.objectives=[{goal:'First',metric:'count',target:'20'},{goal:'Second',metric:'',target:''}];v.state.draft.value.success_criteria='20 in one month'
  await v.state.submit()
  expect(v.mutate).toHaveBeenCalledExactlyOnceWith({name:'Alpha',description:'',user_id:7,objectives:[{goal:'First',metric:'count',target:'20'},{goal:'Second',metric:'',target:''}],success_criteria:'20 in one month'})
  expect(v.emit).toHaveBeenCalledWith('created',42);v.stop()
 })
 it('retains the entire draft after a failed request and never retries automatically',async()=>{
  const v=load({failure:new Error('offline')});expect(typeof v.state.submit).toBe('function');v.state.draft.value.name='Keep me';await v.state.submit();expect(v.state.draft.value.name).toBe('Keep me');expect(v.state.error.value).toBeTruthy();expect(v.mutate).toHaveBeenCalledTimes(1);expect(v.emit).not.toHaveBeenCalled();v.stop()
 })
 it('enforces explicit company end-date requirements',async()=>{
  const v=load({requiredEnd:true});expect(typeof v.state.submit).toBe('function');v.state.draft.value.name='Alpha';await v.state.submit();expect(v.mutate).not.toHaveBeenCalled();v.stop()
 })
 it('requires attestation on AI drafts',async()=>{
  const v=load({draft:{payload:{name:'AI',objectives:[{goal:'Goal'}],success_criteria:'Success'}}});expect(typeof v.state.submit).toBe('function');await v.state.submit();expect(v.mutate).not.toHaveBeenCalled();v.state.attested.value=true;await v.state.submit();expect(v.mutate).toHaveBeenCalledTimes(1);v.stop()
 })
 it('creates with both reviewable AI dates',async()=>{
  const v=load({draft:{payload:{name:'AI dates',date_start:'2030-02-01',date_end:'2030-03-01'}}});v.state.attested.value=true;await v.state.submit()
  expect(v.mutate).toHaveBeenCalledWith(expect.objectContaining({date_start:'2030-02-01',date_end:'2030-03-01'}));v.stop()
 })
 it('prefills no manager when the server names none, and asks for one',async()=>{
  const v=load({managerId:null});expect(v.state.draft.value.user_id).toBeNull();expect(v.state.dirty.value).toBe(false)
  v.state.draft.value.name='Alpha';await v.state.submit();expect(v.mutate).not.toHaveBeenCalled();expect(v.state.fieldErrors.value.user_id).toBe('projects.create.managerRequired')
  v.state.draft.value.user_id=9;await v.state.submit();expect(v.mutate).toHaveBeenCalledWith(expect.objectContaining({user_id:9}));v.stop()
 })
 it('validates basics step, emits next before goals, and maps server field errors to owning step',async()=>{
  const v=load({activeStep:'basics',requiredEnd:true})
  expect(typeof v.exposed.validateStep).toBe('function')
  expect(v.exposed.isPending).toBeDefined()
  expect(v.state.validateStep('basics')).toBe(false)
  expect(v.state.fieldErrors.value.name).toBe('projects.charter.errors.required')
  expect(v.state.fieldErrors.value.date_end).toBe('projects.create.endDateRequired')

  v.state.draft.value.name='Alpha'
  v.state.draft.value.date_end='2030-06-01'
  expect(v.state.validateStep('basics')).toBe(true)

  await v.state.onFormSubmit()
  expect(v.mutate).not.toHaveBeenCalled()
  expect(v.emit).toHaveBeenCalledWith('next')

  v.props.activeStep='goals'
  await v.state.onFormSubmit()
  expect(v.mutate).toHaveBeenCalledTimes(1)
  expect(v.emit).toHaveBeenCalledWith('created',42)
  v.stop()

  const serverFail=load({activeStep:'goals',failure:new ApiError(422,'invalid','اسم مكرر','name')})
  serverFail.state.draft.value.name='Alpha'
  await serverFail.state.submit()
  expect(serverFail.emit).toHaveBeenCalledWith('error-step','basics')
  expect(serverFail.state.fieldErrors.value.name).toBe('اسم مكرر')
  serverFail.stop()
 })
})
