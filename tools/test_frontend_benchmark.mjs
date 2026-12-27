import test from 'node:test'
import assert from 'node:assert/strict'
import { parseArgs, clsWindows, requestKey, summarizeResources, distribution, pairedOrder, compareRequests } from './frontend_benchmark.mjs'

test('CLI refuses remote origins, credentials and incomplete admin pairs', () => {
  const args = ['--base', 'http://127.0.0.1:49943', '--candidate', 'http://127.0.0.1:49944', '--runs', '10', '--out', '/tmp/result.json']
  assert.equal(parseArgs(args).runs, 10)
  for (const url of ['https://example.com', 'http://127.0.0.1.example.com', 'http://u:p@localhost:3000']) assert.throws(() => parseArgs(args.map(x => x === args[1] ? url : x)))
  assert.throws(() => parseArgs([...args, '--admin-base', 'http://localhost:3000']))
  assert.throws(() => parseArgs(args.map(x => x === '10' ? '0' : x)))
})
test('CLS splits at one-second gaps and five-second window, excluding recent input', () => {
  const entries = [{startTime:0,value:.1},{startTime:999,value:.2},{startTime:1999,value:.4},{startTime:2000,value:9,hadRecentInput:true}]
  assert.deepEqual(clsWindows(entries), {value:.4, windows:[{start:0,end:999,value:.30000000000000004},{start:1999,end:1999,value:.4}]})
  assert.equal(clsWindows(Array.from({length:7}, (_,i)=>({startTime:i*900,value:.1}))).windows.length, 2)
})
test('request comparisons retain query parameters and normalize ordering without leaking values', () => {
  assert.equal(requestKey('http://localhost:3000/api/tasks?limit=50&q=a'), '/api/tasks?limit=50&q=a')
  assert.equal(requestKey('http://localhost:3000/api/tasks?q=a&limit=50'), '/api/tasks?limit=50&q=a')
  assert.notEqual(requestKey('http://localhost/api/tasks?limit=10'), requestKey('http://localhost/api/tasks?limit=50'))
  assert.deepEqual(compareRequests(['/api/tasks?limit=50'], ['/api/tasks?limit=10']), {equal:false, baseOnly:['/api/tasks?limit=50'],candidateOnly:['/api/tasks?limit=10']})
})
test('resource totals separate hydration boundary, group, cached transfer and decoded bytes', () => {
  assert.deepEqual(summarizeResources([{name:'http://localhost/a.js',initiatorType:'script',startTime:5,transferSize:120,encodedBodySize:100,decodedBodySize:200},{name:'http://localhost/font.woff2',initiatorType:'css',startTime:15,transferSize:0,encodedBodySize:80,decodedBodySize:80}],10), {before:{js:{count:1,transferBytes:120,encodedBytes:100,decodedBytes:200}},after:{font:{count:1,transferBytes:0,encodedBytes:80,decodedBytes:80}}})
})
test('paired order alternates and statistics preserve measured spread', () => {
  assert.deepEqual(pairedOrder(0), ['base','candidate'])
  assert.deepEqual(pairedOrder(1), ['candidate','base'])
  assert.deepEqual(distribution([4,1,3,2]), {n:4,median:2.5,p75:3.25,min:1,max:4})
})

test('summary reports interaction, CLS, heap, resources and query-sensitive API parity', async () => {
  const {summarizeSamples}=await import('./frontend_benchmark.mjs')
  const common={application:'web',viewport:'mobile',route:'/tasks',cache:'cold',run:1,cls:{value:.1},interaction:{durationMs:40},navigation:{durationMs:100},heap:{deltaBytes:1024},apiRequestCount:1,apiRequests:[{fingerprint:'query-limit-50'}],resources:{before:{js:{encodedBytes:100}},after:{js:{encodedBytes:50}}}}
  const summary=summarizeSamples([{...common,version:'base'},{...common,version:'candidate',apiRequests:[{fingerprint:'query-limit-10'}]}])['web:mobile:/tasks:cold']
  assert.equal(summary.base.clickMs.median,40)
  assert.equal(summary.base.cls.median,.1)
  assert.equal(summary.base.jsEncodedBytes.median,150)
  assert.equal(summary.base.heapDeltaBytes.median,1024)
  assert.equal(summary.apiParity[0].equal,false)
})

test('summary refuses comparison of identity and gzip documents', async () => {
  const {summarizeSamples}=await import('./frontend_benchmark.mjs')
  const sample={application:'web',viewport:'desktop',route:'/login',cache:'cold',run:1,apiRequests:[]}
  const result=summarizeSamples([{...sample,version:'base',documents:[{encoding:'identity'}]},{...sample,version:'candidate',documents:[{encoding:'gzip'}]}])['web:desktop:/login:cold']
  assert.equal(result.compressionParity,false)
})


test('customers selection requires the admin origin pair before a browser can run', () => {
  const args=['--base','http://localhost:3000','--candidate','http://localhost:3001','--out','/tmp/result.json','--only','/customers']
  assert.throws(()=>parseArgs(args), /admin origins/)
  assert.equal(parseArgs([...args,'--admin-base','http://localhost:3002','--admin-candidate','http://localhost:3003']).only,'/customers')
})

test('empty and invalid samples cannot produce successful reports or timing summaries', async () => {
  const benchmark=await import('./frontend_benchmark.mjs')
  const common={application:'web',viewport:'desktop',route:'/tasks',cache:'cold',run:1,version:'base',readyMs:12,apiRequests:[],pageErrors:[],documents:[{status:200,encoding:'identity'}]}
  const failures=[{failure:{code:'timeout'}},{pageErrors:[{name:'TypeError'}]},{documents:[{status:500,encoding:'identity'}]},{apiResponses:[{path:'/api/tasks',status:500}]}]
  const samples=failures.map((failure,i)=>({...common,...failure,run:i+1}))
  assert.deepEqual(benchmark.summarizeSamples(samples),{})
  assert.equal(benchmark.reportFailed({samples:[],summary:{}}),true)
  for(const sample of samples)assert.equal(benchmark.reportFailed({samples:[sample],summary:{}}),true)
  const valid={...common,apiResponses:[{path:'/api/tasks',status:200}]}
  assert.equal(benchmark.reportFailed({samples:[valid],summary:{}}),false)
  assert.equal(benchmark.summarizeSamples([...samples,valid])['web:desktop:/tasks:cold'].base.readyMs.n,1)
})

test('sample records API failure status without query values or request and response bodies', async () => {
  const benchmark=await import('./frontend_benchmark.mjs')
  assert.equal(typeof benchmark.sample,'function')
  for(const [status,path,method,admin,expected] of [[200,'/api/tasks','GET',false,false],[500,'/api/tasks','GET',false,false],[404,'/api/commercial/v1/subscription','GET',false,true],[500,'/api/commercial/v1/subscription','GET',false,false],[404,'/api/tasks','GET',false,false],[404,'/api/commercial/v1/subscription','POST',false,false],[404,'/api/commercial/v1/subscription','GET',true,false]]) {
    const listeners=new Map()
    let closed=false
    const request={url:()=> 'http://localhost'+path+'?q=private-query',method:()=>method,resourceType:()=> 'fetch',postData:()=>{throw new Error('must not read body')}}
    const response={request:()=>request,url:request.url,status:()=>status,headers:()=>({}),body:()=>{throw new Error('must not read body')}}
    const page={bringToFront:async()=>{},on:(event,callback)=>listeners.set(event,callback),addInitScript:async()=>{},goto:async()=>{listeners.get('request')(request);listeners.get('response')(response)},waitForFunction:async()=>{},waitForTimeout:async()=>{},evaluate:async fn=>String(fn).includes('getEntriesByType')?{shifts:[],resources:[],ttfbMs:1}:1,close:async()=>{closed=true}}
    const context={newPage:async()=>page,newCDPSession:async()=>({send:async()=>({})})}
    const result=await (await benchmark.sample(context,'http://localhost','/tasks',admin,'cold',false,false)).finish()
    assert.equal(result.apiResponses[0].status,status)
    assert.equal(result.apiResponses[0].path,path)
    assert.equal(result.apiResponses[0].method,method)
    assert.equal(result.apiResponses[0].expected,expected)
    assert.deepEqual(result.apiResponses[0].queryKeys,['q'])
    assert.equal(JSON.stringify(result).includes('private-query'),false)
    assert.equal(Boolean(result.failure),status>=400&&!expected)
    assert.equal(benchmark.reportFailed({samples:[result],summary:{}}),status>=400&&!expected)
    assert.equal(closed,true)
  }
})


test('request budgets compare initial calls only, separating cold and warm duplicate costs', async () => {
  const {summarizeSamples}=await import('./frontend_benchmark.mjs')
  const common={application:'web',viewport:'desktop',route:'/tasks',run:1,documents:[{status:200,encoding:'gzip'}]}
  const task={method:'GET',fingerprint:'tasks-filter-50'},summary={method:'GET',fingerprint:'tasks-summary'}
  const samples=[
    {...common,cache:'cold',version:'base',initialApiRequests:[task,task,summary],apiRequests:[task,task,summary]},
    {...common,cache:'cold',version:'candidate',initialApiRequests:[task,summary],apiRequests:[task,summary]},
    {...common,cache:'warm',version:'base',initialApiRequests:[task],apiRequests:[task,summary,summary]},
    {...common,cache:'warm',version:'candidate',initialApiRequests:[task],apiRequests:[task,task,task,summary]},
  ]
  const result=summarizeSamples(samples)
  const cold=result['web:desktop:/tasks:cold'].requestBudget,warm=result['web:desktop:/tasks:warm'].requestBudget
  assert.equal(cold?.comparable,true)
  assert.equal(cold.base.requestCount.median,3)
  assert.equal(cold.candidate.requestCount.median,2)
  assert.equal(cold.deltas.requestCount.median,-1)
  assert.equal(cold.deltas.duplicateCount.median,-1)
  assert.equal(cold.pairs[0].requests.find(row=>row.baseCount===2).candidateCount,1)
  assert.equal(warm.base.requestCount.median,1)
  assert.equal(warm.deltas.requestCount.median,0)
  assert.equal(JSON.stringify(cold).includes('tasks-filter-50'),false)
})

test('request budgets guard missing, invalid and ambiguous repetitions in both directions', async () => {
  const {summarizeSamples}=await import('./frontend_benchmark.mjs')
  const common={application:'web',viewport:'desktop',route:'/tasks',cache:'warm',documents:[{status:200,encoding:'gzip'}],apiRequests:[],initialApiRequests:[]}
  const samples=[
    {...common,run:1,version:'base'},
    {...common,run:2,version:'candidate'},
    {...common,run:3,version:'base'}, {...common,run:3,version:'candidate',failure:{code:'timeout'}},
    {...common,run:4,version:'base'}, {...common,run:4,version:'base'}, {...common,run:4,version:'candidate'},
    {...common,run:5,version:'base'}, {...common,run:5,version:'candidate',initialApiRequests:undefined},
  ]
  const budget=summarizeSamples(samples)['web:desktop:/tasks:warm'].requestBudget
  assert.equal(budget?.comparable,false)
  assert.equal(budget.pairs.length,5)
  assert.deepEqual(budget.pairs.map(pair=>pair.reasons),[
    ['missing-candidate'],['missing-base'],['invalid-candidate'],['duplicate-base'],['missing-initial-requests-candidate'],
  ])
  assert.equal(budget.deltas.requestCount.n,0)
  assert.equal(budget.deltas.requestCount.median,null)
})

test('request budgets distinguish changed queries and methods from duplicate-only savings', async () => {
  const {summarizeSamples}=await import('./frontend_benchmark.mjs')
  const common={application:'web',viewport:'desktop',route:'/tasks',cache:'cold',run:1,apiRequests:[],documents:[{status:200,encoding:'gzip'}]}
  for(const request of [{method:'GET',fingerprint:'different-query'},{method:'POST',fingerprint:'same-query'}]) {
    const budget=summarizeSamples([
      {...common,version:'base',initialApiRequests:[{method:'GET',fingerprint:'same-query'}]},
      {...common,version:'candidate',initialApiRequests:[request]},
    ])['web:desktop:/tasks:cold'].requestBudget
    assert.equal(budget?.comparable,false)
    assert.deepEqual(budget.pairs[0].reasons,['workload-mismatch'])
    assert.equal(budget.pairs[0].workload.baseOnly.length,1)
    assert.equal(budget.pairs[0].workload.candidateOnly.length,1)
    assert.equal(budget.deltas.requestCount.median,null)
  }
})


test('request budgets preserve legacy captures and report increases without imposing timing gates', async () => {
  const {summarizeSamples,reportFailed}=await import('./frontend_benchmark.mjs')
  const common={application:'web',viewport:'desktop',route:'/tasks',cache:'cold',run:1,apiRequests:[],documents:[{status:200,encoding:'gzip'}]}
  const samples=[
    {...common,version:'base',readyMs:1,initialApiRequests:[{fingerprint:'legacy-query'}]},
    {...common,version:'candidate',readyMs:99999,initialApiRequests:[{fingerprint:'legacy-query'},{fingerprint:'legacy-query'}]},
  ]
  const summary=summarizeSamples(samples),budget=summary['web:desktop:/tasks:cold'].requestBudget
  assert.equal(budget.comparable,true)
  assert.equal(budget.deltas.requestCount.median,1)
  assert.equal(budget.deltas.duplicateCount.median,1)
  assert.equal(reportFailed({samples,summary}),false)
  const empty=summarizeSamples(samples.map(sample=>({...sample,initialApiRequests:[]})))['web:desktop:/tasks:cold'].requestBudget
  assert.equal(empty.comparable,true)
  assert.equal(empty.base.requestCount.median,0)
  assert.equal(empty.deltas.requestCount.median,0)
})

test('request budgets reject malformed captures and exclude incompatible pairs from cost distributions', async () => {
  const {summarizeSamples}=await import('./frontend_benchmark.mjs')
  const common={application:'web',viewport:'desktop',route:'/tasks',cache:'cold',apiRequests:[],initialApiRequests:[],documents:[{status:200,encoding:'gzip'}]}
  const samples=[
    {...common,run:1,version:'base'}, {...common,run:1,version:'candidate'},
    {...common,run:2,version:'base'}, {...common,run:2,version:'candidate',initialApiRequests:[{}]},
    {...common,run:3,version:'base'}, {...common,run:3,version:'candidate',documents:[{status:200,encoding:'identity'}]},
  ]
  const budget=summarizeSamples(samples)['web:desktop:/tasks:cold'].requestBudget
  assert.equal(budget.comparable,false)
  assert.deepEqual(budget.pairs.map(pair=>pair.reasons),[[],['missing-initial-requests-candidate'],['compression-mismatch']])
  assert.equal(budget.base.requestCount.n,1)
  assert.equal(budget.deltas.requestCount.median,0)
})
