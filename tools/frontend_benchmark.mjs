#!/usr/bin/env node
// Local mock-only browser benchmark. No field INP claim is made by this lab tool.
import { writeFile, rename } from 'node:fs/promises'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { createHash } from 'node:crypto'

export function parseArgs(argv) {
  const options = { runs: 10 }
  const names = new Map([['--base','base'],['--candidate','candidate'],['--admin-base','adminBase'],['--admin-candidate','adminCandidate'],['--runs','runs'],['--out','out'],['--only','only']])
  for (let i=0;i<argv.length;i+=2) {
    const key = names.get(argv[i])
    if (!key || !argv[i+1] || argv[i+1].startsWith('--')) throw new Error('Expected --base URL --candidate URL --runs N --out FILE [--admin-base URL --admin-candidate URL] [--only /path]')
    options[key] = argv[i+1]
  }
  for (const key of ['base','candidate','adminBase','adminCandidate']) {
    if (!options[key]) { if (['base','candidate'].includes(key)) throw new Error(`Missing ${key}`); continue }
    const url = new URL(options[key])
    if (url.protocol !== 'http:' || !['127.0.0.1','localhost','[::1]'].includes(url.hostname) || url.username || url.password || url.search || url.hash || url.pathname !== '/') throw new Error('Only credential-free HTTP loopback origins are allowed')
    options[key] = url.origin
  }
  if (!!options.adminBase !== !!options.adminCandidate) throw new Error('Both admin origins are required')
  options.runs = Number(options.runs)
  if (!Number.isInteger(options.runs) || options.runs < 1 || options.runs > 100 || !options.out) throw new Error('runs must be 1–100 and out is required')
  if (options.only && !['/login','/','/tasks','/customers'].includes(options.only)) throw new Error('Unknown --only route')
  if (options.only === '/customers' && !options.adminBase) throw new Error('/customers requires both admin origins')
  return options
}
export function clsWindows(entries) {
  const windows=[]
  for (const entry of [...entries].filter(e=>!e.hadRecentInput).sort((a,b)=>a.startTime-b.startTime)) {
    let window=windows.at(-1)
    if (!window || entry.startTime-window.end >= 1000 || entry.startTime-window.start >= 5000) { window={start:entry.startTime,end:entry.startTime,value:0}; windows.push(window) }
    window.end=entry.startTime; window.value+=entry.value
  }
  return {value:Math.max(0,...windows.map(w=>w.value)),windows}
}
export function requestKey(value) {
  const url=new URL(value,'http://localhost'); url.searchParams.sort()
  return url.pathname+url.search
}
export function compareRequests(base,candidate) {
  const counts=values=>{const map=new Map();for(const key of values)map.set(key,(map.get(key)||0)+1);return map}
  const a=counts(base),b=counts(candidate), baseOnly=[],candidateOnly=[]
  for(const key of new Set([...a.keys(),...b.keys()])) {const d=(a.get(key)||0)-(b.get(key)||0);for(let i=0;i<Math.abs(d);i++)(d>0?baseOnly:candidateOnly).push(key)}
  return {equal:!baseOnly.length&&!candidateOnly.length,baseOnly,candidateOnly}
}
function safeRequest(value) {
  const url=new URL(value,'http://localhost')
  return {path:url.pathname,queryKeys:[...new Set(url.searchParams.keys())].sort(),fingerprint:createHash('sha256').update(requestKey(value)).digest('hex')}
}
export function summarizeResources(entries,boundary) {
  const out={before:{},after:{}}
  for(const e of entries) {
    const path=new URL(e.name,'http://localhost').pathname
    const group=/\.(?:m?js)$/.test(path)||e.initiatorType==='script'?'js':/\.css$/.test(path)?'css':/\.(?:woff2?|ttf|otf)$/.test(path)?'font':/\.(?:png|svg|webp|jpg|jpeg|gif|avif)$/.test(path)?'image':path.includes('/api/')?'api':'other'
    const phase=e.startTime<=boundary?'before':'after'
    const row=out[phase][group]??={count:0,transferBytes:0,encodedBytes:0,decodedBytes:0}
    row.count++; row.transferBytes+=e.transferSize||0;row.encodedBytes+=e.encodedBodySize||0;row.decodedBytes+=e.decodedBodySize||0
  }
  return out
}
export function distribution(values) {
  const sorted=values.filter(Number.isFinite).sort((a,b)=>a-b)
  if(!sorted.length)return {n:0,median:null,p75:null,min:null,max:null}
  const quantile=q=>{const n=(sorted.length-1)*q,l=Math.floor(n);return sorted[l]+(sorted[Math.ceil(n)]-sorted[l])*(n-l)}
  return {n:sorted.length,median:quantile(.5),p75:quantile(.75),min:sorted[0],max:sorted.at(-1)}
}
export const pairedOrder=run=>run%2?['candidate','base']:['base','candidate']

function observePage({selector}) {
  performance.setResourceTimingBufferSize(3000)
  const state={shifts:[],longTasks:[],lcp:0,hydratedAt:null}
  window.__frontendBenchmark=state
  const poll=()=>{
    const root=document.querySelector('#__nuxt')
    const app=window.useNuxtApp?.() ?? root?.__vue_app__?.$nuxt ?? root?.__vue_app__?.config?.globalProperties?.$nuxt
    if(app?.isHydrating===false && [...document.querySelectorAll(selector)].some(e=>!e.disabled&&e.getBoundingClientRect().width>0)) {state.hydratedAt=performance.now();return}
    requestAnimationFrame(poll)
  }
  requestAnimationFrame(poll)
  for(const [type,accept] of [ ['layout-shift',e=>state.shifts.push({startTime:e.startTime,value:e.value,hadRecentInput:e.hadRecentInput})], ['longtask',e=>state.longTasks.push(e.duration)], ['largest-contentful-paint',e=>state.lcp=e.startTime] ]) {
    try {new PerformanceObserver(list=>list.getEntries().forEach(accept)).observe({type,buffered:true})} catch { /* Chromium versions may lack a metric; null is reported. */ }
  }
}
function readySelector(route,admin) {
  return admin?'main input, main button':route==='/login'?'button[type="submit"]':route==='/tasks'?'[data-testid="kpi-toggle"]':'[data-testid="global-search-trigger"], [data-testid="kpi-toggle"]'
}
async function ready(page,route,admin) {
  await page.waitForFunction(selector=>{
    const root=document.querySelector('#__nuxt')
    const app=window.useNuxtApp?.() ?? root?.__vue_app__?.$nuxt ?? root?.__vue_app__?.config?.globalProperties?.$nuxt
    return app?.isHydrating===false && [...document.querySelectorAll(selector)].some(e=>!e.disabled&&e.getBoundingClientRect().width>0)
  },readySelector(route,admin),{timeout:15000})
  return page.evaluate(()=>window.__frontendBenchmark.hydratedAt ?? performance.now())
}
async function frames(page) { await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))) }
async function interaction(page,route,admin) {
  if(route==='/login')return {kind:'login-enabled',durationMs:null}
  const toggle=page.locator('[data-testid="kpi-toggle"]').first()
  const search=page.locator('[data-testid="global-search-trigger"]').first()
  let control,kind
  if(await toggle.isVisible()){control=toggle;kind='kpi-toggle'}
  else if(await search.isVisible()){control=search;kind='search-palette'}
  else if(admin){control=page.locator('[data-testid="customer-row"]').filter({visible:true}).first();kind='customer-detail'}
  else return {kind:'no-stable-control',durationMs:null}
  const before=await page.evaluate(()=>performance.now())
  const expanded=await control.getAttribute('aria-expanded')
  const pressed=await control.getAttribute('aria-pressed')
  await control.click({timeout:5000})
  if(kind==='customer-detail')await page.locator('[data-testid="customer-badges"]').waitFor({state:'visible',timeout:10000})
  else if(kind==='search-palette')await page.locator('[data-testid="command-palette"]').waitFor({state:'visible',timeout:5000})
  else if(pressed!==null) await page.waitForFunction(({pressed})=>document.querySelector('[data-testid="kpi-toggle"]')?.getAttribute('aria-pressed')!==pressed,{pressed},{timeout:5000})
  else if(expanded!==null)await page.waitForFunction(({expanded})=>document.querySelector('[data-testid="kpi-toggle"]')?.getAttribute('aria-expanded')!==expanded,{expanded},{timeout:5000})
  await frames(page)
  const durationMs=await page.evaluate(start=>performance.now()-start,before)
  if(kind==='customer-detail') {await page.evaluate(async()=>{const app=document.querySelector('#__nuxt').__vue_app__.$nuxt;await app.$router.push('/customers')});await page.locator('[data-testid="customers-result-count"]').waitFor({state:'visible',timeout:10000})}
  else if(kind==='search-palette')await page.keyboard.press('Escape');else await control.click({timeout:5000})
  return {kind,durationMs,verified:kind==='search-palette'||kind==='customer-detail'||pressed!==null||expanded!==null}
}
async function navigation(page,origin,route,admin,repeatNavigation) {
  if(route==='/login')return null
  const target=admin?'/customers/cust-alpha':route==='/tasks'?'/':'/tasks'
  const before=await page.evaluate(()=>performance.now())
  const push=async path=>{
    await page.evaluate(async path=>{
      const root=document.querySelector('#__nuxt')
      const app=window.useNuxtApp?.() ?? root?.__vue_app__?.$nuxt ?? root?.__vue_app__?.config?.globalProperties?.$nuxt
      await app.$router.push(path)
    },path)
    await page.waitForURL(url=>url.pathname===path,{timeout:15000})
    await page.locator('main').waitFor({state:'visible',timeout:5000})
    await page.waitForFunction(()=>{
      const main=document.querySelector('main')
      return main?.textContent.trim().length>0 && !main.querySelector('[aria-busy="true"]')
    },undefined,{timeout:10000})
    if(path==='/tasks')await page.locator('[data-testid="tasks-result-count"]').waitFor({state:'visible',timeout:10000})
    else if(path==='/')await page.locator('[data-testid="foundation-home"]').waitFor({state:'visible',timeout:10000})
    else if(path==='/customers')await page.locator('[data-testid="customers-result-count"]').waitFor({state:'visible',timeout:10000})
    else await page.locator('[data-testid="customer-badges"]').waitFor({state:'visible',timeout:10000})
    await frames(page)
  }
  await push(target)
  const durationMs=await page.evaluate(start=>performance.now()-start,before)
  if(repeatNavigation)for(const path of [route,target,route])await push(path)
  return {target,kind:'nuxt-router',durationMs,completed:repeatNavigation?4:1}
}
export async function sample(context,origin,route,admin,cache,mobile,repeatNavigation) {
  const page=await context.newPage();await page.bringToFront();const cdp=await context.newCDPSession(page)
  await cdp.send('Network.enable')
  if(mobile)await cdp.send('Network.emulateNetworkConditions',{offline:false,latency:80,downloadThroughput:5*1000*1000/8,uploadThroughput:5*1000*1000/8})
  if(mobile)await cdp.send('Emulation.setCPUThrottlingRate',{rate:4})
  await cdp.send('Performance.enable')
  const requests=[],pageErrors=[],responses=[],apiResponses=[]
  page.on('request',request=>{if(new URL(request.url()).pathname.startsWith('/api/'))requests.push({...safeRequest(request.url()),method:request.method()})})
  page.on('pageerror',error=>pageErrors.push({name:error.name}))
  page.on('response',response=>{
    if(new URL(response.url()).pathname.startsWith('/api/')) {
      const details={...safeRequest(response.url()),method:response.request().method(),status:response.status()}
      // useShellNotice treats a company without a subscription as an empty notice.
      details.expected=!admin&&details.method==='GET'&&details.path==='/api/commercial/v1/subscription'&&details.status===404
      apiResponses.push(details)
    }
    if(response.request().resourceType()==='document')responses.push({status:response.status(),encoding:response.headers()['content-encoding']||'identity'})
  })
  await page.addInitScript(observePage,{selector:readySelector(route,admin)})
  const result={cache,route,apiRequests:requests,apiResponses,pageErrors,documents:responses}
  try {
    await page.goto(origin+route,{waitUntil:'domcontentloaded',timeout:30000})
    result.readyMs=await ready(page,route,admin)
    // A bounded observer interval records post-hydration async assets and layout shifts.
    await page.waitForTimeout(1000)
    await frames(page)
    const measurements=await page.evaluate(()=>{
      const nav=performance.getEntriesByType('navigation')[0],state=window.__frontendBenchmark
      return {ttfbMs:nav?.responseStart-nav?.requestStart,fcpMs:performance.getEntriesByName('first-contentful-paint')[0]?.startTime??null,lcpMs:state.lcp||null,shifts:state.shifts,longestTaskMs:state.longTasks.length?Math.max(...state.longTasks):0,resources:performance.getEntriesByType('resource').map(e=>({name:e.name,initiatorType:e.initiatorType,startTime:e.startTime,transferSize:e.transferSize,encodedBodySize:e.encodedBodySize,decodedBodySize:e.decodedBodySize}))}
    })
    result.initialApiRequests=[...requests];result.initialApiRequestCount=requests.length
    const {resources,shifts,...metrics}=measurements
    Object.assign(result,metrics,{cls:clsWindows(shifts),resources:summarizeResources(resources,result.readyMs)})
    return {result,finish:async()=>{
      try {
    await page.bringToFront()
    if(cache==='cold'){result.apiRequestCount=requests.length;return result}
    result.interaction=await interaction(page,route,admin)
    const before=(await cdp.send('Performance.getMetrics')).metrics.find(x=>x.name==='JSHeapUsedSize')?.value??null
    result.navigation=await navigation(page,origin,route,admin,repeatNavigation)
    const after=(await cdp.send('Performance.getMetrics')).metrics.find(x=>x.name==='JSHeapUsedSize')?.value??null
    result.heap={beforeBytes:before,afterBytes:after,deltaBytes:before===null||after===null?null:after-before}
    result.apiRequestCount=requests.length
      } catch(error) {process.stderr.write(error.message.split('\n')[0].replace(/https?:\/\/[^\s]+/g,'[local-url]')+'\n');result.failure={name:error.name,phase:'interaction-navigation',code:error.name==='TimeoutError'?'timeout':'browser-failure'}}
      finally {
        await page.close()
        if(!result.failure&&apiResponses.some(failedApiResponse))result.failure={phase:'api-response',code:'http-error'}
      }
      return result
    }}
  } catch(error) {process.stderr.write(error.message.split('\n')[0].replace(/https?:\/\/[^\s]+/g,'[local-url]')+'\n');result.failure={name:error.name,phase:'sample',code:error.name==='TimeoutError'?'timeout':'browser-failure'}}
  if(result.failure)await page.close()
  return {result,finish:async()=>result}
}
function failedApiResponse(response) {
  return response.status>=400&&!response.expected
}
function validSample(sample) {
  return !sample.failure && !sample.pageErrors?.length && !sample.documents?.some(response=>response.status>=400) && !sample.apiResponses?.some(failedApiResponse)
}
export function reportFailed(report) {
  return !report.samples.length || report.samples.some(sample=>!validSample(sample)) || Object.values(report.summary).some(summary=>!summary.compressionParity)
}
function initialRequestCounts(sample) {
  if (!Array.isArray(sample.initialApiRequests) || sample.initialApiRequests.some(request=>!request || typeof request.fingerprint!=='string' || !request.fingerprint)) return null
  const counts=new Map()
  for (const request of sample.initialApiRequests) {
    // Older reports omit methods. They remain comparable to one another, but
    // cannot silently match a capture that distinguishes GET from POST.
    const key=createHash('sha256').update(JSON.stringify([request.method??null,request.fingerprint])).digest('hex')
    counts.set(key,(counts.get(key)||0)+1)
  }
  return counts
}
function summarizeRequestBudget(samples) {
  const pairs=[]
  for (const run of new Set(samples.map(sample=>sample.run))) {
    const pair={run,comparable:false,reasons:[]},counts={}
    for (const version of ['base','candidate']) {
      const matches=samples.filter(sample=>sample.run===run&&sample.version===version)
      if(matches.length!==1){pair.reasons.push(`${matches.length?'duplicate':'missing'}-${version}`);continue}
      if(!validSample(matches[0])){pair.reasons.push(`invalid-${version}`);continue}
      counts[version]=initialRequestCounts(matches[0])
      if(!counts[version]){pair.reasons.push(`missing-initial-requests-${version}`);continue}
      const requestCount=[...counts[version].values()].reduce((sum,count)=>sum+count,0)
      pair[version]={requestCount,uniqueCount:counts[version].size,duplicateCount:requestCount-counts[version].size}
    }
    if(!pair.reasons.length) {
      const base=samples.find(sample=>sample.run===run&&sample.version==='base'),candidate=samples.find(sample=>sample.run===run&&sample.version==='candidate')
      if(base.documents?.[0]?.encoding!==candidate.documents?.[0]?.encoding)pair.reasons.push('compression-mismatch')
      pair.workload=compareRequests([...counts.base.keys()],[...counts.candidate.keys()])
      if(!pair.workload.equal)pair.reasons.push('workload-mismatch')
      pair.requests=[...new Set([...counts.base.keys(),...counts.candidate.keys()])].sort().map(fingerprint=>{
        const baseCount=counts.base.get(fingerprint)||0,candidateCount=counts.candidate.get(fingerprint)||0
        return {fingerprint,baseCount,candidateCount,delta:candidateCount-baseCount}
      })
      pair.comparable=!pair.reasons.length
      if(pair.comparable)pair.deltas=Object.fromEntries(Object.keys(pair.base).map(metric=>[metric,pair.candidate[metric]-pair.base[metric]]))
    }
    pairs.push(pair)
  }
  const matched=pairs.filter(pair=>pair.comparable)
  const summarize=version=>Object.fromEntries(['requestCount','uniqueCount','duplicateCount'].map(metric=>[metric,distribution(matched.map(pair=>pair[version][metric]))]))
  return {scope:'initial-browser-api',comparable:!!pairs.length&&matched.length===pairs.length,pairs,base:summarize('base'),candidate:summarize('candidate'),deltas:summarize('deltas')}
}
export function summarizeSamples(samples) {
  const groups={}
  for(const s of samples.filter(validSample)) {
    const key=[s.application,s.viewport,s.route,s.cache].join(':')
    const row=groups[key]??={base:[],candidate:[]};row[s.version].push(s)
  }
  return Object.fromEntries(Object.entries(groups).map(([key,versions])=>{
    const row={}
    const metrics={readyMs:s=>s.readyMs,ttfbMs:s=>s.ttfbMs,fcpMs:s=>s.fcpMs,lcpMs:s=>s.lcpMs,longestTaskMs:s=>s.longestTaskMs,clickMs:s=>s.interaction?.durationMs,navigationMs:s=>s.navigation?.durationMs,cls:s=>s.cls?.value,heapDeltaBytes:s=>s.heap?.deltaBytes,apiRequestCount:s=>s.apiRequestCount,jsEncodedBytes:s=>s.resources?Object.values(s.resources).reduce((sum,phase)=>sum+(phase.js?.encodedBytes||0),0):null}
    for(const version of ['base','candidate'])row[version]=Object.fromEntries(Object.entries(metrics).map(([metric,get])=>[metric,distribution(versions[version].map(get))]))
    row.compressionParity=versions.base.every(a=>{const b=versions.candidate.find(b=>b.run===a.run);return !!b&&a.documents?.[0]?.encoding===b.documents?.[0]?.encoding})
    row.apiParity=versions.base.map(a=>{const b=versions.candidate.find(b=>b.run===a.run);return {run:a.run,...compareRequests(a.apiRequests.map(r=>r.fingerprint),b?.apiRequests.map(r=>r.fingerprint)||[])}})
    row.regressions=Object.fromEntries(Object.keys(row.base).map(metric=>{const a=row.base[metric].median,b=row.candidate[metric].median;return [metric,{delta:a===null||b===null?null:b-a,percent:!a||b===null?null:(b-a)/a*100}]}))
    row.requestBudget=summarizeRequestBudget(samples.filter(sample=>[sample.application,sample.viewport,sample.route,sample.cache].join(':')===key))
    return [key,row]
  }))
}
export async function main(argv=process.argv.slice(2)) {
  const options=parseArgs(argv)
  const {chromium}=await import('playwright')
  const browser=await chromium.launch({headless:true,args:['--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1, EXCLUDE [::1]']})
  const report={schemaVersion:1,startedAt:new Date().toISOString(),conditions:{runs:options.runs,mobile:{cpuSlowdown:4,rttMs:80,downloadMbps:5},desktop:{cpuSlowdown:1,network:'native'},session:'local-mock',browser:browser.version(),cls:'session windows excluding recent input',interaction:'warm lab click-to-observed-render; not field INP',heapRepeat:'four transitions on first warm repetition; one thereafter',resourceBoundary:'enabled control proxy for hydration',apiScope:'browser only; Nuxt upstream counts must be measured separately'},samples:[]}
  const save=async()=>{report.summary=summarizeSamples(report.samples);const temp=options.out+'.tmp';await writeFile(temp,JSON.stringify(report,null,2)+'\n');await rename(temp,options.out)}
  const targets=[{application:'web',base:options.base,candidate:options.candidate,routes:['/login','/','/tasks']}]
  if(options.adminBase)targets.push({application:'vendor',base:options.adminBase,candidate:options.adminCandidate,routes:['/customers']})
  try {
    for(let run=0;run<options.runs;run++)for(const target of targets)for(const viewport of [{name:'desktop',width:1440,height:900},{name:'mobile',width:390,height:844}])for(const route of target.routes.filter(r=>!options.only||options.only===r))for(const version of pairedOrder(run)) {
      const origin=target[version],context=await browser.newContext({viewport:{width:viewport.width,height:viewport.height},isMobile:viewport.name==='mobile',deviceScaleFactor:1})
      try {
        if(target.application==='web'&&route!=='/login')await context.addCookies([{name:'session_id',value:'liwan-ui-mock',url:origin}])
        if(target.application==='vendor') {
          const {ADMIN_PASSWORD,TOTP_CODE,OWNER_EMAIL}=await import('../apps/vendor-admin/e2e/mock-settings.mjs')
          const auth=await context.request.post(origin+'/api/auth/fallback',{headers:{origin},data:{email:OWNER_EMAIL,password:ADMIN_PASSWORD,totp_code:TOTP_CODE},timeout:15000,maxRedirects:0})
          if(!auth.ok())throw new Error('Vendor mock authentication refused')
        }
        const captures=[]
        for(const cache of ['cold','warm'])captures.push(await sample(context,origin,route,target.application==='vendor',cache,viewport.name==='mobile',run===0))
        for(const capture of captures) {
          const result=await capture.finish()
          report.samples.push({...result,run:run+1,application:target.application,viewport:viewport.name,version})
          await save();process.stderr.write(`${run+1}/${options.runs} ${target.application} ${viewport.name} ${route} ${version} ${result.cache} ${result.failure?'FAILED':'ok'}\n`)
        }
      } finally {await context.close()}
    }
    report.completedAt=new Date().toISOString();await save();if(reportFailed(report))process.exitCode=1
  } finally {await browser.close()}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(resolve(process.argv[1])).href)main().catch(error=>{process.stderr.write(`${error.name}: ${error.message}\n`);process.exitCode=1})
