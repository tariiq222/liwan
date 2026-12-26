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
