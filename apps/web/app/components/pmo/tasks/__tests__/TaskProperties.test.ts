import {resolve} from 'node:path'
import {computed,ref,watch,defineComponent,h} from 'vue'
import {afterEach,describe,expect,it,vi} from 'vitest'
import * as dates from '@internationalized/date'
import {renderShared} from '@liwan/ui/test/helpers/renderShared'
import {taskDetail} from '../../../../../stories/fixtures/pmo'
import {validateTaskDates} from '../../../../utils/projectDateBounds'
import {STATE_LABEL_KEY} from '../../../../composables/taskState'
import {deadlineFromDay} from '../taskDeadline'
import {loadSetup,useRiyadhTimezone} from './harness'
const child={__esModule:true,default:defineComponent({setup:()=>()=>h('div')})}
describe('task core properties without planning',()=>{
 it('keeps the ordinary deadline and suppresses project and milestone reads',async()=>{
  const queries:any[]=[]
  const html=await renderShared(resolve(import.meta.dirname,'../TaskProperties.vue'),{task:{...taskDetail(),planning_enabled:false}}, {}, {globals:{useAccess:()=>({can:()=>false})},modules:{
   '@internationalized/date':dates,
   '@/utils/listFormat':{joinList:(values:string[])=>values.join(',')},
   '@liwan/ui/app/composables/calendarDate':{formatLiwanDate:()=>'',formatLiwanDateTime:()=>''},
   '@/composables/taskState':{STATE_LABEL_KEY:new Proxy({},{get:(_,key)=>String(key)})},
   '@/composables/useTasks':{useUpdateTask:()=>({mutate:vi.fn()})},
   '@/composables/useMilestones':{useMilestones:(id:any)=>{queries.push(id);return{data:ref([])}}},
   '@/composables/useProjects':{useProject:(id:any)=>{queries.push(id);return{data:ref(undefined)}}},
   '@/utils/projectDateBounds':{validateTaskDates},
   './taskDeadline':{deadlineFromDay},
   './AssigneePicker.vue':child,'./MilestoneSelect.vue':child,'./PrioritySelect.vue':child,'@/components/shared/form/TagPicker.vue':child,
  }})
  expect(queries.map(query=>query.value)).toEqual([null,null])
  expect(html).toContain('task-deadline')
  expect(html).not.toContain('task-milestone-label')
 })
})
describe('task deadline edit path',()=>{
 useRiyadhTimezone()
 // A test may switch the zone; the next one must find the suite's zone again, pass or fail.
 afterEach(()=>{process.env.TZ='Asia/Riyadh'})
 function load(overrides:Record<string,unknown>={},milestones:unknown[]=[]){
  const task=taskDetail(overrides),mutate=vi.fn()
  const bindings={
   _defineComponent:defineComponent,ref,computed,watch,CalendarDate:dates.CalendarDate,parseDate:dates.parseDate,
   formatLiwanDate:()=>'',formatLiwanDateTime:()=>'',STATE_LABEL_KEY,
   useI18n:()=>({t:(key:string)=>key}),useHydrated:()=>ref(true),useAccess:()=>({can:()=>false}),useUpdateTask:()=>({mutate}),
   useMilestones:()=>({data:ref(milestones)}),useProject:()=>({data:ref(undefined)}),validateTaskDates,deadlineFromDay,
   joinList:(values:string[])=>values.join(','),AssigneePicker:child,MilestoneSelect:child,PrioritySelect:child,TagPicker:child,
  }
  return {task,mutate,...loadSetup(import.meta.dirname,'../TaskProperties.vue','task-properties',bindings,{task})}
 }
 it('does not fetch project dates and milestones for a task-only reader',()=>{
  const {state,stop}=load({can_read_project:false,planning_enabled:true})
  expect(state.projectId.value).toBeNull()
  stop()
 })
 it('does not grant global tag creation from task approval',()=>{
  const {state,stop}=load({can_approve:true})
  expect(state.canCreateTags.value).toBe(false)
  stop()
 })
 it('writes the picked local day at its own wall clock, not the UTC day',()=>{
  const {task,mutate,state,stop}=load()
  state.timeDraft.value='23:59'
  state.onDeadlineDateChange('2030-03-01')
  expect(mutate).toHaveBeenCalledExactlyOnceWith({id:task.id,patch:{date_deadline:'2030-03-01T20:59:00Z'}})
  stop()
 })
 it('checks the milestone bounds on the UTC date the server checks, in a zone west of UTC',()=>{
  process.env.TZ='America/New_York'
  const {task,mutate,state,stop}=load({milestone:{id:2,name:'Legacy'}},[{id:2,name:'Legacy',start_date:'2030-01-01',deadline:'2030-02-01'}])
  state.timeDraft.value='23:59'
  state.onDeadlineDateChange('2030-02-01')
  expect(mutate).not.toHaveBeenCalled()
  expect(state.deadlineError.value).toBe('tasks.schedule.deadlineOutsideMilestone')
  state.timeDraft.value='09:00'
  state.onDeadlineDateChange('2030-02-01')
  expect(mutate).toHaveBeenCalledExactlyOnceWith({id:task.id,patch:{date_deadline:'2030-02-01T14:00:00Z'}})
  expect(state.deadlineError.value).toBeNull()
  stop()
 })
})
