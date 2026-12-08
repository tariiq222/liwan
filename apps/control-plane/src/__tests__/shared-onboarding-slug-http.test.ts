import { afterAll, beforeAll, expect, it, vi } from 'vitest'
import type { Pool } from 'pg'
import { signMock as signServiceRequest, mockSessionQuery } from './helpers/vendor-session.js'
import { createApp } from '../http.js'
import { onboardSharedTenant } from '../shared/onboarding.js'
vi.mock('../shared/onboarding.js', async importOriginal => ({
  ...await importOriginal<typeof import('../shared/onboarding.js')>(),
  onboardSharedTenant: vi.fn(), sharedProvisioningProgress: vi.fn(), sharedOnboardingEnabled: vi.fn(async () => true),
}))
const key='shared-onboarding-slug-http-synthetic-key-'.repeat(2)
const path='/v1/shared/tenants'
const config={installationId:'onboarding-slug-test',key,inventoryPath:'/unused',stateDir:'/unused',repositoryRoot:'/unused',python:'python3',tenantRegistryPath:'/unused/registry.json'}
const client={release(){},async query(sql:string,params:unknown[]=[]){
  const session=mockSessionQuery(sql,params);if(session)return session
  if(sql.startsWith('SELECT 1 FROM vendor_accounts WHERE id'))return {rows:[{}],rowCount:1}
  if(sql.startsWith('SELECT role FROM vendor_account_roles'))return {rows:[{role:'owner'}],rowCount:1}
  if(sql.startsWith('INSERT INTO service_nonces'))return {rows:[{nonce:'fresh'}],rowCount:1}
  if(['BEGIN','COMMIT','ROLLBACK'].includes(sql)||sql.startsWith('DELETE FROM service_nonces'))return {rows:[],rowCount:0}
  throw Error('unexpected SQL:'+sql)
}}
const pool={connect:async()=>client} as unknown as Pool
const server=createApp(pool,config)
const onboarding={request_id:'11111111-1111-4111-8111-111111111111',name:'Acme',catalog_version:'v1',catalog_tier:'core',
  admin_name:'Admin',admin_login:'admin@example.com',slug:'acme',reason:'Enroll tenant'}
let origin:string
beforeAll(async()=>{
  vi.stubEnv('LIWAN_TENANCY_MODE','shared')
  await new Promise<void>(resolve=>server.listen(0,'127.0.0.1',resolve))
  const address=server.address();if(!address||typeof address==='string')throw Error('missing address')
  origin=`http://127.0.0.1:${address.port}`
})
afterAll(async()=>{vi.unstubAllEnvs();await new Promise<void>(resolve=>server.close(()=>resolve()))})
async function post(value:unknown){
  const body=JSON.stringify(value)
  return fetch(origin+path,{method:'POST',body,headers:{...signServiceRequest({method:'POST',path,body,actor:7,issuer:config.installationId,key}),'content-type':'application/json'}})
}
it('answers a taken workspace slug with 409 and its own code, not 503',async()=>{
  vi.mocked(onboardSharedTenant).mockRejectedValueOnce(Error('workspace_slug_unavailable'))
  const response=await post(onboarding)
  expect(response.status).toBe(409)
  expect(await response.json()).toMatchObject({code:'workspace_slug_unavailable'})
})
it('keeps a real outage at 503',async()=>{
  vi.mocked(onboardSharedTenant).mockRejectedValueOnce(Error('connection terminated'))
  const response=await post(onboarding)
  expect(response.status).toBe(503)
  expect((await response.json()).code).toBe('service_unavailable')
})
