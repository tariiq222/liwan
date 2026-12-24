import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import type { IvrGraph } from '../../../composables/telephony/ivrRouting'

type Node = { type: string; children: Node[]; parent: Node | null; props: Record<string, any>; text: string; style: { display: string } }
const node = (type = 'root', text = ''): Node => ({ type, text, children: [], parent: null, props: {}, style: { display: '' } })
const renderer = Vue.createRenderer<Node, Node>({ patchProp: (el, key, _old, value) => { el.props[key] = value }, insert(child, parent, anchor) { if(child.parent)child.parent.children.splice(child.parent.children.indexOf(child),1);child.parent=parent;const index=anchor?parent.children.indexOf(anchor):-1;parent.children.splice(index<0?parent.children.length:index,0,child) }, remove(child) { if(child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1) }, createElement: type => node(type), createText: text => node('text', text), createComment: () => node('comment'), setText: (el,text) => {el.text=text}, setElementText: (el,text) => {el.text=text;el.children=[]}, parentNode: el => el.parent, nextSibling: el => el.parent?.children[el.parent.children.indexOf(el)+1] ?? null })
const all = (root: Node): Node[] => [root,...root.children.flatMap(all)]
const byId = (root:Node,id:string) => all(root).find(item=>item.props['data-testid']===id)!
function mountDiagram(disabled = false) {
 const filename = new URL('../TelephonyIvrDiagram.vue',import.meta.url).pathname
 const code = ts.transpileModule(compileScript(parse(readFileSync(filename,'utf8'),{filename}).descriptor,{id:'ivr',inlineTemplate:true}).content,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText
 const exports: {default?:Vue.Component} = {}
 const selected:string[]=[]
 const hydrated = Vue.ref(!disabled)
 new Function('require','exports','useI18n','useHydrated',code)((name:string)=>{if(name==='vue')return Vue;throw new Error(name)},exports,()=>({t:(key:string)=>key,locale:Vue.ref('ar')}),()=>hydrated)
 const graph:IvrGraph={nodes:[{id:'did:1:+966111111111',kind:'did',label:'+966111111111',column:0,row:0},{id:'menu:main',kind:'menu',menuKey:'main',label:'Main',column:2,row:0},{id:'fallback:main',kind:'fallback',menuKey:'main',label:'',column:3,row:1}],edges:[{from:'did:1:+966111111111',to:'menu:main',kind:'next'},{from:'menu:main',to:'fallback:main',kind:'fallback'}]}
 const app=renderer.createApp({render:()=>Vue.h(exports.default!,{graph,selected:'menu:main',highlight:['menu:main','fallback:main'],destinationLabels:{},'onSelect':(id:string)=>selected.push(id)})})
 app.component('UButton',Vue.defineComponent({props:['label','disabled'],setup(props,{attrs}){return()=>Vue.h('button',{...attrs,disabled:props.disabled},props.label)}}))
 const root=node();app.mount(root)
 return {app,root,selected,hydrated}
}
describe('visual IVR diagram controls',()=>{
 it('selects a node and its branch with real keyboard-operable buttons',()=>{
  const screen=mountDiagram()
  byId(screen.root,'ivr-node-menu:main').props.onClick()
  byId(screen.root,'ivr-edge-1').props.onClick()
  expect(screen.selected).toEqual(['menu:main','fallback:main'])
  expect(byId(screen.root,'ivr-svg').props.style.width).toBe('1288px')
  expect(byId(screen.root,'ivr-node-fallback:main').props['aria-current']).toBe('step')
  expect(byId(screen.root,'ivr-viewport').props.class).toContain('bg-elevated')
  screen.app.unmount()
 })
 it('starts disabled until hydration and exposes zoom, pan and fit controls',async()=>{
  const screen=mountDiagram(true)
  expect(byId(screen.root,'ivr-node-menu:main').props.disabled).toBe(true)
  for(const id of ['zoom-in','zoom-out','fit']) expect(byId(screen.root,`ivr-${id}`).props.disabled).toBe(true)
  screen.hydrated.value=true;await Vue.nextTick()
  expect(byId(screen.root,'ivr-node-menu:main').props.disabled).toBe(false)
  byId(screen.root,'ivr-node-menu:main').props.onClick()
  expect(screen.selected).toEqual(['menu:main'])
  screen.app.unmount()
 })
})

import * as contracts from '@liwan/contracts'
import { ApiError } from '../../../composables/useApi'
import * as routing from '../../../composables/telephony/ivrRouting'
import { vi } from 'vitest'
function mountPrompts(locks:{disabled?:boolean;readonly?:boolean}={}) {
 const filename=new URL('../TelephonyPromptManager.vue',import.meta.url).pathname
 const code=ts.transpileModule(compileScript(parse(readFileSync(filename,'utf8'),{filename}).descriptor,{id:'prompts',inlineTemplate:true}).content,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS,esModuleInterop:true}}).outputText
 const api=vi.fn(async()=>({contentBase64:'UklGRg=='}))
 const exports:{default?:Vue.Component}={}
 const globals={ref:Vue.ref,computed:Vue.computed,watch:Vue.watch,onBeforeUnmount:Vue.onBeforeUnmount,useI18n:()=>({t:(key:string)=>key}),useHydrated:()=>Vue.ref(true),useApi:()=>({$api:api})}
 const modules:Record<string,unknown>={'vue':Vue,'@liwan/contracts':contracts,'../../composables/telephony/ivrRouting':routing,'../../composables/useApi':{ApiError}}
 new Function('require','exports',...Object.keys(globals),code)((name:string)=>{if(name in modules)return modules[name];throw new Error(name)},exports,...Object.values(globals))
 const configs=[{menus:[],bindings:[],closedPromptId:7}]
 const app=renderer.createApp({render:()=>Vue.h(exports.default!,{prompts:[{id:7,name:'Closed',durationMs:5000},{id:8,name:'Welcome',durationMs:2000}],configs,disabled:false,...locks})})
 const container=Vue.defineComponent({setup(_,{slots}){return()=>Vue.h('div',null,slots.default?.())}})
 for(const name of ['SharedRecordSection','SharedSubCard','UFormField','UAlert'])app.component(name,container)
 app.component('UButton',Vue.defineComponent({props:['label','disabled'],setup(props,{attrs}){return()=>Vue.h('button',{...attrs,disabled:props.disabled},props.label)}}))
 app.component('UInput',Vue.defineComponent({props:['modelValue','disabled'],emits:['update:modelValue'],setup(props,{attrs,emit}){return()=>Vue.h('input',{...attrs,disabled:props.disabled,onInput:(v:string)=>emit('update:modelValue',v)})}}))
 app.component('SharedEmptyState',container)
 app.component('SharedInlineConfirm',Vue.defineComponent({emits:['confirm','cancel'],setup(_,{emit}){return()=>Vue.h('button',{'data-testid':'confirm-remove',onClick:()=>emit('confirm')})}}))
 const root=node();app.mount(root)
 return{app,root,api}
}
describe('IVR prompt media management',()=>{
 it('loads the normalized preview and protects draft/active references from deletion',async()=>{
  const screen=mountPrompts()
  expect(byId(screen.root,'prompt-delete-7').props.disabled).toBe(true)
  expect(byId(screen.root,'prompt-delete-8').props.disabled).toBe(false)
  byId(screen.root,'prompt-preview-8').props.onClick()
  await new Promise(resolve=>setTimeout(resolve));await Vue.nextTick()
  expect(byId(screen.root,'prompt-audio').props.src).toBe('data:audio/wav;base64,UklGRg==')
  screen.app.unmount()
 })
 it('still plays a recording in a read-only workspace and offers no upload or delete',async()=>{
  const screen=mountPrompts({disabled:true,readonly:true})
  expect(byId(screen.root,'prompt-upload')).toBeUndefined()
  expect(byId(screen.root,'prompt-delete-8')).toBeUndefined()
  expect(byId(screen.root,'prompt-preview-8').props.disabled).toBe(false)
  byId(screen.root,'prompt-preview-8').props.onClick()
  await new Promise(resolve=>setTimeout(resolve));await Vue.nextTick()
  expect(byId(screen.root,'prompt-audio').props.src).toBe('data:audio/wav;base64,UklGRg==')
  screen.app.unmount()
 })
 it('does not resurrect a deleted greeting when its older preview finishes',async()=>{
  const screen=mountPrompts()
  let resolvePreview!:(value:{contentBase64:string})=>void
  screen.api.mockImplementationOnce(()=>new Promise(resolve=>{resolvePreview=resolve}))
  byId(screen.root,'prompt-preview-8').props.onClick();await Vue.nextTick()
  byId(screen.root,'prompt-delete-8').props.onClick();await Vue.nextTick()
  byId(screen.root,'confirm-remove').props.onClick();await new Promise(resolve=>setTimeout(resolve));await Vue.nextTick()
  resolvePreview({contentBase64:'UklGRg=='})
  await new Promise(resolve=>setTimeout(resolve));await Vue.nextTick()
  expect(byId(screen.root,'prompt-audio')).toBeUndefined()
  screen.app.unmount()
 })
 it('rejects wrong file format locally before sending any upload',async()=>{
  const screen=mountPrompts()
  byId(screen.root,'prompt-file').props.onChange({target:{files:[{name:'bad.exe',size:20}],value:'bad.exe'}})
  await Vue.nextTick()
  expect(byId(screen.root,'prompt-upload').props.disabled).toBe(true)
  expect(screen.api).not.toHaveBeenCalled()
  screen.app.unmount()
 })
})
import * as destinations from '../../../composables/telephony/destinationDraft'
function mountEditor(initial?: contracts.TelephonyIvrConfig, locks:{disabled?:boolean;readonly?:boolean}={}) {
 const filename=new URL('../TelephonyIvrEditor.vue',import.meta.url).pathname
 const code=ts.transpileModule(compileScript(parse(readFileSync(filename,'utf8'),{filename}).descriptor,{id:'editor',inlineTemplate:true}).content,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS,esModuleInterop:true}}).outputText
 const exports:{default?:Vue.Component}={}
 const modules:Record<string,unknown>={'vue':Vue,'@liwan/contracts':contracts,'../../composables/telephony/ivrRouting':routing,'../../composables/telephony/destinationDraft':destinations,'./TelephonyIvrDiagram.vue':Vue.defineComponent({emits:['select'],setup(_,{emit}){return()=>Vue.h('div',null,[Vue.h('button',{'data-testid':'select-menu',onClick:()=>emit('select','menu:main')}),Vue.h('button',{'data-testid':'select-number',onClick:()=>emit('select','did:2:+966111111111')})])}}),'./TelephonyDestinationField.vue':Vue.defineComponent({render:()=>Vue.h('div')})}
 const globals={ref:Vue.ref,computed:Vue.computed,watch:Vue.watch,useHydrated:()=>Vue.ref(true),useI18n:()=>({t:(key:string)=>key})}
 new Function('require','exports',...Object.keys(globals),code)((name:string)=>{if(name in modules)return modules[name];throw new Error(name)},exports,...Object.values(globals))
 const value=Vue.ref<contracts.TelephonyIvrConfig>(initial ?? {menus:[{key:'main',name:'Main',promptId:4,timeoutSeconds:5,attempts:2,options:[{digit:'1',destination:{type:'extension',extensionId:9}}],fallback:{type:'hangup'}}],bindings:[{lineId:2,number:'+966111111111',menuKey:'main'}],closedPromptId:null})
 const app=renderer.createApp({render:()=>Vue.h(exports.default!,{modelValue:value.value,active:JSON.parse(JSON.stringify(value.value)),lines:[{id:2,name:'Main',numbers:[{number:'+966111111111',followBusinessHours:false,destination:null}]}],hours:undefined,prompts:[{id:4,name:'Welcome',durationMs:1000}],extensions:[{value:'9',label:'1009'}],queues:[],disabled:false,...locks,'onUpdate:modelValue':(next:contracts.TelephonyIvrConfig)=>{value.value=next}})})
 const container=Vue.defineComponent({setup(_,{slots}){return()=>Vue.h('div',null,slots.default?.())}})
 for(const name of ['SharedRecordSection','SharedSubCard','UFormField','UAlert','SharedEmptyState'])app.component(name,container)
 app.component('UButton',Vue.defineComponent({props:['label','disabled'],setup(props,{attrs}){return()=>Vue.h('button',{...attrs,disabled:props.disabled},props.label)}}))
 for(const name of ['UInput','USelect','USwitch'])app.component(name,Vue.defineComponent({props:['modelValue','disabled'],emits:['update:modelValue'],setup(props,{attrs,emit}){return()=>Vue.h('input',{...attrs,value:props.modelValue,disabled:props.disabled,onInput:(v:string)=>emit('update:modelValue',v)})}}))
 const root=node();app.mount(root);return{app,root,value}
}
describe('IVR editor draft interactions',()=>{
 it('offers a writer a new menu and takes it from a reader',async()=>{
  const writer=mountEditor()
  expect(byId(writer.root,'ivr-add-menu').props.disabled).toBe(false)
  writer.app.unmount()
  const reader=mountEditor(undefined,{disabled:true,readonly:true})
  expect(byId(reader.root,'ivr-add-menu')).toBeUndefined()
  reader.app.unmount()
 })
 it('keeps listening to a menu greeting while the draft is locked',async()=>{
  const screen=mountEditor(undefined,{disabled:true,readonly:true})
  byId(screen.root,'select-menu').props.onClick();await Vue.nextTick()
  const listen=all(screen.root).find(item=>item.type==='button'&&item.text==='telephony.ivr.prompts.listen')!
  expect(listen.props.disabled).toBe(false)
  expect(byId(screen.root,'ivr-add-option')).toBeUndefined()
  screen.app.unmount()
 })
 it('restores direct routing by removing only a draft number binding',async()=>{
  const screen=mountEditor()
  byId(screen.root,'select-number').props.onClick();await Vue.nextTick()
  expect(byId(screen.root,'ivr-binding').props.items.every((item:{value:string})=>item.value !== '')).toBe(true)
  byId(screen.root,'ivr-binding').props.onInput(':direct')
  await Vue.nextTick()
  expect(screen.value.value.bindings).toEqual([])
  expect(screen.value.value.menus[0]!.name).toBe('Main')
  screen.app.unmount()
 })
 it('offers safe submenus, protects referenced menus and opens a one-option child',async()=>{
  const config: contracts.TelephonyIvrConfig={menus:[{key:'main',name:'Main',promptId:4,timeoutSeconds:5,attempts:2,options:[{digit:'1',destination:{type:'menu',menuKey:'child'}}],fallback:{type:'hangup'}},{key:'child',name:'Child',promptId:4,timeoutSeconds:5,attempts:2,options:[{digit:'1',destination:{type:'extension',extensionId:9}}],fallback:{type:'hangup'}}],bindings:[{lineId:2,number:'+966111111111',menuKey:'main'}],closedPromptId:null}
  const screen=mountEditor(config)
  byId(screen.root,'select-menu').props.onClick();await Vue.nextTick()
  expect(byId(screen.root,'ivr-option-menu-0').props.items).toEqual([{value:'main',label:'Main',disabled:true},{value:'child',label:'Child',disabled:false}])
  byId(screen.root,'ivr-open-submenu-0').props.onClick();await Vue.nextTick()
  expect(byId(screen.root,'ivr-remove-menu').props.disabled).toBe(true)
  expect(byId(screen.root,'ivr-option-digit-0').props.value).toBe('1')
  byId(screen.root,'ivr-option-type-0').props.onInput('menu');await Vue.nextTick()
  expect(screen.value.value.menus[1]!.options[0]!.destination.type).toBe('extension')
  expect(byId(screen.root,'ivr-graph-error')).toBeDefined()
  byId(screen.root,'ivr-menu-back').props.onClick();await Vue.nextTick()
  expect(byId(screen.root,'ivr-option-menu-0').props.value).toBe('child')
  expect(byId(screen.root,'ivr-graph-error')).toBeUndefined()
  screen.app.unmount()
 })
 it('prevents removing an active bound menu and edits its digit destination controls',async()=>{
  const screen=mountEditor()
  byId(screen.root,'select-menu').props.onClick();await Vue.nextTick()
  expect(byId(screen.root,'ivr-remove-menu').props.disabled).toBe(true)
  byId(screen.root,'ivr-option-digit-0').props.onInput('2');await Vue.nextTick()
  expect(screen.value.value.menus[0]!.options[0]!.digit).toBe('2')
  byId(screen.root,'ivr-add-option').props.onClick();await Vue.nextTick()
  expect(screen.value.value.menus[0]!.options.map(option=>option.digit)).toEqual(['2','0'])
  screen.app.unmount()
 })
})

import { useIvrWorkspace } from '../../../composables/telephony/useIvrWorkspace'
async function mountWorkspacePage(allowed = true, conflict = false, writable = allowed) {
 const filename=new URL('../TelephonyIvrWorkspace.vue',import.meta.url).pathname
 const code=ts.transpileModule(compileScript(parse(readFileSync(filename,'utf8'),{filename}).descriptor,{id:'workspace-page',inlineTemplate:true}).content,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS,esModuleInterop:true}}).outputText
 const initial={revision:3,draft:routing.emptyIvr(),active:routing.emptyIvr(),pending:false}
 const stored=Vue.ref(initial)
 const api=vi.fn(async(path:string,options:{method?:string;body?:any})=>{
  if(path==='/api/v1/telephony/ivr' && options.method==='PUT'){if(conflict)throw new ApiError(409,'conflict','Concurrent update');return{...stored.value,revision:4,draft:options.body.draft}}
  if(path==='/api/v1/telephony/ivr/activate')return{...stored.value,pending:true}
  if(path==='/api/v1/telephony/ivr')return stored.value
  if(path==='/api/v1/telephony/business-hours')return{timezone:'Asia/Riyadh',weekly:[],exceptions:[],closedDestination:null}
  return{items:[],total:0}
 })
 const cache=new Map<string,Vue.Ref<any>>()
 const queries:any[]=[]
 const useQuery=(options:any)=>{
  queries.push(options)
  const data=Vue.ref<any>();const error=Vue.ref<any>(null);const loading=Vue.ref(true)
  const refetch=async()=>{try{data.value=await options.queryFn({signal:undefined});error.value=null}catch(failure){error.value=failure}finally{loading.value=false}return{data:data.value,error:error.value,isError:!!error.value}}
  if(options.enabled.value)void refetch()
  cache.set(JSON.stringify(options.queryKey),data)
  return{data,error,isLoading:loading,isError:Vue.computed(()=>!!error.value),refetch}
 }
 const editor=Vue.defineComponent({props:['modelValue','disabled'],emits:['update:modelValue'],setup(props,{emit}){return()=>Vue.h('button',{'data-testid':'edit-draft',disabled:props.disabled,onClick:()=>emit('update:modelValue',{...props.modelValue,closedPromptId:7})})}})
 const exports:{default?:Vue.Component}={}
 const globals={ref:Vue.ref,computed:Vue.computed,watch:Vue.watch,useI18n:()=>({t:(key:string)=>key}),useHydrated:()=>Vue.ref(true),useAccess:()=>({can:()=>writable,canView:()=>allowed}),useMe:()=>({me:Vue.ref({})}),useApi:()=>({$api:api})}
 vi.stubGlobal('useI18n',globals.useI18n)
 const modules:Record<string,unknown>={'vue':Vue,'@liwan/contracts':contracts,'@tanstack/vue-query':{useQuery,useQueryClient:()=>({setQueryData:(key:unknown,value:any)=>{cache.get(JSON.stringify(key))!.value=value;stored.value=value}})},'@/modules/registry':{hasFeature:(_me:unknown,key:string)=>key==='telephony.ivr'},'@/composables/telephony/ivrRouting':routing,'@/composables/telephony/useIvrWorkspace':{useIvrWorkspace},'@/composables/telephony/linePresentation':{TELEPHONY_LINES_KEY:['telephony','lines'],TELEPHONY_EXTENSIONS_KEY:['telephony','extensions']},'@/composables/telephony/queuePresentation':{TELEPHONY_QUEUES_KEY:['telephony','queues']},'@/composables/telephony/destinationDraft':destinations,'./TelephonyIvrReview.vue':Vue.defineComponent({render:()=>Vue.h('div')}),'@/components/telephony/TelephonyIvrEditor.vue':editor,'@/components/telephony/TelephonyPromptManager.vue':Vue.defineComponent({render:()=>Vue.h('div')})}
 new Function('require','exports',...Object.keys(globals),code)((name:string)=>{if(name in modules)return modules[name];throw new Error(name)},exports,...Object.values(globals))
 const app=renderer.createApp(exports.default!)
 const container=Vue.defineComponent({setup(_,{slots}){return()=>Vue.h('div',null,[slots.default?.(),slots.actions?.()])}})
 for(const name of ['SharedSettingsPage','SharedPageHeader','SharedRecordSection','SharedSubCard','UAlert','UTabs','UBadge','UIcon'])app.component(name,container)
 app.component('SharedUnsavedChanges',Vue.defineComponent({props:['dirty'],setup(props){return()=>Vue.h('div',{'data-testid':'draft-guard','data-dirty':props.dirty})}}))
 app.component('SharedForbiddenState',Vue.defineComponent({render:()=>Vue.h('div',{'data-testid':'forbidden'})}))
 app.component('SharedPageState',Vue.defineComponent({props:['loading','error'],setup(props,{slots}){return()=>Vue.h('div',null,!props.loading&&!props.error?slots.default?.():[])}}))
 app.component('UButton',Vue.defineComponent({props:['label','disabled'],setup(props,{attrs}){return()=>Vue.h('button',{...attrs,disabled:props.disabled},props.label)}}))
 app.component('SharedInlineConfirm',Vue.defineComponent({emits:['confirm'],setup(_,{emit}){return()=>Vue.h('button',{'data-testid':'confirm-activate',onClick:()=>emit('confirm')})}}))
 const errors:unknown[]=[];app.config.errorHandler=error=>errors.push(error)
 const root=node();app.mount(root)
 for(let i=0;i<3;i++){await new Promise(resolve=>setTimeout(resolve));await Vue.nextTick()}
 expect(errors).toEqual([])
 return{app,root,api,stored,queries}
}
describe('routed IVR workspace API integration',()=>{
 it('saves a revisioned draft before confirmation and keeps the active route while synchronization is pending',async()=>{
  const screen=await mountWorkspacePage()
  expect(byId(screen.root,'ivr-publication-bar')).toBeDefined()
  expect(all(screen.root).some(item=>item.text==='telephony.ivr.directStatus')).toBe(true)
  expect(byId(screen.root,'ivr-workspace-tabs')).toBeDefined()
  byId(screen.root,'edit-draft').props.onClick();await Vue.nextTick()
  expect(byId(screen.root,'draft-guard').props['data-dirty']).toBe(true)
  expect(all(screen.root).some(item=>item.text==='telephony.ivr.unsaved')).toBe(true)
  expect(byId(screen.root,'ivr-activate').props.disabled).toBe(true)
  byId(screen.root,'ivr-workspace-tabs').props['onUpdate:modelValue']('simulator');await Vue.nextTick()
  expect(byId(screen.root,'draft-guard').props['data-dirty']).toBe(true)
  byId(screen.root,'ivr-workspace-tabs').props['onUpdate:modelValue']('routing');await Vue.nextTick()
  byId(screen.root,'ivr-save').props.onClick();await new Promise(resolve=>setTimeout(resolve));await Vue.nextTick()
  expect(screen.api.mock.calls.find(call=>call[1].method==='PUT')).toEqual(['/api/v1/telephony/ivr',{method:'PUT',body:{revision:3,draft:{menus:[],bindings:[],closedPromptId:7}},schema:contracts.TelephonyIvrSchema}])
  byId(screen.root,'ivr-activate').props.onClick();await Vue.nextTick()
  expect(screen.api.mock.calls.some(call=>call[0].endsWith('/activate'))).toBe(false)
  byId(screen.root,'confirm-activate').props.onClick();await new Promise(resolve=>setTimeout(resolve));await Vue.nextTick()
  expect(screen.stored.value.pending).toBe(true)
  expect(all(screen.root).some(item=>item.text==='telephony.ivr.pendingShort')).toBe(true)
  expect(screen.stored.value.active.closedPromptId).toBeNull()
  expect(screen.queries[0].refetchInterval({state:{data:screen.stored.value}})).toBe(2500)
  expect(byId(screen.root,'draft-guard').props['data-dirty']).toBe(false)
  screen.app.unmount()
 })
 it('shows one conflict notice and keeps local edits until explicit reload',async()=>{
  const screen=await mountWorkspacePage(true,true)
  byId(screen.root,'edit-draft').props.onClick();await Vue.nextTick()
  byId(screen.root,'ivr-save').props.onClick();await new Promise(resolve=>setTimeout(resolve));await Vue.nextTick()
  expect(all(screen.root).filter(item=>item.props.description==='app.settingsConflict')).toHaveLength(1)
  expect(all(screen.root).some(item=>item.props.description==='Concurrent update')).toBe(false)
  expect(all(screen.root).some(item=>item.text==='telephony.ivr.saveFirst')).toBe(false)
  expect(byId(screen.root,'draft-guard').props['data-dirty']).toBe(true)
  expect(byId(screen.root,'ivr-save').props.disabled).toBe(true)
  const reload=all(screen.root).find(item=>item.type==='button' && item.text==='app.reloadCurrent')!
  expect(reload.props.disabled).toBe(false)
  reload.props.onClick();await new Promise(resolve=>setTimeout(resolve));await Vue.nextTick()
  expect(byId(screen.root,'draft-guard').props['data-dirty']).toBe(false)
  expect(all(screen.root).some(item=>item.props.description==='app.settingsConflict')).toBe(false)
  screen.app.unmount()
 })
 it('does not fetch private IVR data or show an editor without management access',async()=>{
  const screen=await mountWorkspacePage(false)
  expect(Boolean(byId(screen.root,'forbidden'))).toBe(true)
  expect(Boolean(byId(screen.root,'edit-draft'))).toBe(false)
  expect(screen.api).not.toHaveBeenCalled()
  screen.app.unmount()
 })
 it('shows the menus of a read-only telephony with no save or activate control',async()=>{
  const screen=await mountWorkspacePage(true,false,false)
  expect(Boolean(byId(screen.root,'forbidden'))).toBe(false)
  expect(byId(screen.root,'edit-draft').props.disabled).toBe(true)
  expect(byId(screen.root,'ivr-save')).toBeUndefined()
  expect(byId(screen.root,'ivr-activate')).toBeUndefined()
  screen.app.unmount()
 })
})
