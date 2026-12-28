import {readFileSync} from 'node:fs'
import {resolve} from 'node:path'
import {compileScript,parse} from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import {projectDetail} from '../../../../../stories/fixtures/pmo'
import {useSettingsForm} from '../../../../composables/settings/useSettingsForm'
import {ApiError} from '../../../../composables/useApi'
import {plainTextFromHtml} from '../../../../utils/meetingMinutesForm'
import {plainTextToTaskHtml} from '../../../../utils/taskCreatePolicy'
beforeEach(()=>vi.stubGlobal('useI18n',()=>({t:(key:string)=>key})))
afterEach(()=>vi.unstubAllGlobals())
function load() {
 const filename=resolve(import.meta.dirname,'../ProjectSettingsForm.vue')
 const script=compileScript(parse(readFileSync(filename,'utf8'),{filename}).descriptor,{id:'settings'}).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm,'').replace('export default','return')
 const props=Vue.reactive({project:structuredClone(projectDetail)})
 let failure:unknown=null
 const mutate=vi.fn(async(input:any)=>{if(failure)throw failure;return {...props.project,...input.patch,name:input.patch.name ?? props.project.name,updated_at:'v3'}})
 const refetch=vi.fn(async()=>({data:props.project,isError:false}))
 const stages:any[]=[]
 const stage=()=>{const mutation=vi.fn();stages.push(mutation);return{mutate:mutation,isPending:Vue.ref(false)}}
 const bindings={_defineComponent:Vue.defineComponent,ref:Vue.ref,computed:Vue.computed,watch:Vue.watch,useSettingsForm,ApiError,plainTextFromHtml,plainTextToTaskHtml,useI18n:()=>({t:(k:string)=>k}),useHydrated:()=>Vue.ref(true),useRoute:()=>({query:{},fullPath:'/projects/1/settings'}),useToast:()=>({add:vi.fn()}),useProject:()=>({refetch}),useUpdateProject:()=>({mutateAsync:mutate,isPending:Vue.ref(false)}),useAddStage:stage,useDeleteStage:stage,useReorderStages:stage,useUpdateStage:stage,...Object.fromEntries(['FollowerList','ProjectArchiveAction','ProjectToolsSettings','ProjectBasicsFields','ProjectGeneralForm','ProjectStatusSelect','StageListEditor'].map(name=>[name,{}]))}
 const component=new Function(...Object.keys(bindings),ts.transpileModule(script,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.None}}).outputText)(...Object.values(bindings))
 const scope=Vue.effectScope();const state=scope.run(()=>component.setup(props,{expose:()=>{}}));return {state,props,mutate,refetch,stages,setFailure:(value:unknown)=>{failure=value},stop:()=>scope.stop()}
}
describe('core settings draft recovery',()=>{
 it('edits the stored HTML description as plain text and sends it back as HTML only when changed',async()=>{
  const v=load();v.props.project={...v.props.project,description_html:'<p>اختبار<br>A &amp; B</p>',updated_at:'v2'};await Vue.nextTick()
  expect(v.state.basics.value.description).toBe('اختبار\nA & B')
  v.state.basics.value.name='Renamed';await v.state.basicsForm.save()
  expect(v.mutate.mock.calls[0]![0].patch).not.toHaveProperty('description')
  v.state.basics.value.description='<b>\nsecond';await v.state.basicsForm.save()
  expect(v.mutate.mock.calls[1]![0].patch.description).toBe('&lt;b&gt;<br>second');v.stop()
 })
 it('blocks every stage mutation on an archived project',()=>{
  const v=load();v.props.project.active=false
  expect(v.state.stagesBusy.value).toBe(true)
  v.state.onAddStage('Stage');v.state.onRenameStage(1,'Rename');v.state.onFoldStage(1,true);v.state.onReorderStages([1]);v.state.onDeleteStage(1)
  expect(v.stages.every((mutation:any)=>mutation.mock.calls.length===0)).toBe(true);v.stop()
 })
 it('preserves edits across a concurrent session and saves after explicit reload',async()=>{
  const v=load();v.state.basics.value.name='Local draft'
  v.props.project={...v.props.project,name:'Other session',updated_at:'v2'};await Vue.nextTick()
  expect(v.state.basics.value.name).toBe('Local draft');expect(v.state.basicsForm.state.value.conflict).toBe(true)
  await v.state.basicsForm.save();expect(v.mutate).not.toHaveBeenCalled()
  await v.state.basicsForm.reload();v.state.basics.value.name='Reviewed change';await v.state.basicsForm.save()
  expect(v.mutate).toHaveBeenCalledExactlyOnceWith({id:1,patch:{name:'Reviewed change',expected_updated_at:'v2'}});v.stop()
 })
 it('maps a stale server token to explicit recovery and keeps revert functional',async()=>{
  const v=load();v.state.basics.value.name='Keep me';v.setFailure(new ApiError(409,'stale_write','stale'));await v.state.basicsForm.save()
  expect(v.state.basics.value.name).toBe('Keep me');expect(v.state.basicsForm.state.value.conflict).toBe(true)
  v.state.basicsForm.revert();expect(v.state.basics.value.name).toBe(projectDetail.name)
  v.props.project={...v.props.project,updated_at:'v2'};v.setFailure(null);await v.state.basicsForm.reload();v.state.basics.value.name='After reload';await v.state.basicsForm.save()
  expect(v.mutate.mock.calls[1]).toEqual([{id:1,patch:{name:'After reload',expected_updated_at:'v2'}}]);v.stop()
 })
})
