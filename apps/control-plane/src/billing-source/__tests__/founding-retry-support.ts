import { randomUUID } from 'node:crypto'
import { mkdtemp, realpath, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Pool } from 'pg'
import type { Config } from '../../config.js'
import { transaction } from '../../db.js'
import { createFencedStorageAdapter, ensureTenantStorageSchema } from '../../shared/fenced-adapter.js'
import { hostOperatorActor } from '../../shared/registry-store.js'
import { publishOnboarding, requireOnboardingAuthority, reserveOnboarding } from '../../shared/onboarding.js'
import { vendorActorIssuer } from '../../admin-auth/grants.js'
import { vendorAccount } from '../../__tests__/helpers/vendor-session.js'
import { SourceError, type FoundingRetryEligibility } from '../client.js'
import { runFoundingPass } from '../founding.js'
import { applySnapshot } from '../snapshot-store.js'
import { MAPPING, snapshotOf } from './support.js'
import { foundingExecutionRequestSchema, sameExecutionBinding, sameExecutionGrant, type FoundingExecutionBinding, type FoundingExecutionGrant, type FoundingExecutionState } from '../founding-execution-wire.js'

let sequence = 0
export async function foundingRetryFixture(pool: Pool) {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'liwan-founding-retry-')))
  const runtime = { schemaVersion: 1, projectName: 'liwan-saas-founding-retry', composeFile: join(root, 'compose.yml'), envFile: join(root, 'runtime.env'), stateDir: root, domainSuffix: 'retry.test' }
  await writeFile(runtime.composeFile, 'services: {}\n'); await writeFile(runtime.envFile, '')
  await writeFile(join(root, 'runtime.json'), JSON.stringify(runtime))
  const team = { name: 'Support', login: 'support@retry.test' }
  const config = { installationId: 'founding-retry-test', repositoryRoot: fileURLToPath(new URL('../../../../..', import.meta.url)), python: 'python3',
    sharedRuntimeConfigPath: join(root, 'runtime.json'), tenantRegistryPath: join(root, 'registry.json'), founding: { supportAccount: team },
    billingSource: { mapping: MAPPING, sourceUrl: 'https://source.example.test', key: 'test', pullIntervalMs: 300_000, alertAfterMs: 60_000 } } as Config
  await pool.query("UPDATE control_plane_state SET founding_enabled_since=clock_timestamp()-interval '1 minute',restored_at=NULL")
  await pool.query("UPDATE billing_source_pull_state SET last_success_started_at=now() WHERE feed='subscriptions'")
  await ensureTenantStorageSchema({ pool })
  const at = (database: string) => { const url = new URL(pool.options.connectionString!); url.pathname = `/${database}`; return url.toString() }
  const physicalAdapter = (databaseName: string) => createFencedStorageAdapter({ controlPool: pool, connect: async database => {
    if (database !== databaseName) throw new Error('unexpected fixture database')
    return { pool: new Pool({ connectionString: at(new URL(pool.options.connectionString!).pathname.slice(1)) }) }
  } })
  return {
    config,
    async create(stage: 'prepared' | 'started' | null = 'prepared', options: { preserveExisting?: boolean; original?: boolean } = {}) {
      // Previous failed cases must stay quarantined and must not trigger the global two-customer pause in another test.
      if (!options.preserveExisting) {
        await pool.query("UPDATE shared_onboardings SET stage='active',founding=NULL WHERE founding_sha256 IS NOT NULL AND stage<>'active'")
        await pool.query("UPDATE shared_jobs SET state='verified' WHERE state IN ('queued','running','needs_intervention')")
        await pool.query("UPDATE billing_source_founding_retries SET state='stopped',completed_at=clock_timestamp() WHERE state IN ('pending','checking')")
      }
      const id = Date.now() * 100 + ++sequence
      const base = snapshotOf({})
      const snapshot = snapshotOf({ id, revision: 3, status: 'active', delivery_state: 'failed',
        customer: { id, external_ref: `retry-${id}` }, admin: { name: 'Admin', login: `admin${id}@retry.test` },
        company_profile: { ...base.company_profile, logo_url: null } })
      await transaction(pool, client => applySnapshot(client, snapshot, 'pull', { mapping: MAPPING, now: () => new Date(), supportAccount: team }))
      await runFoundingPass(pool, { config, client: { getLogo: async () => { throw new SourceError('http_404') } }, log: () => {} })
      const subscription = (await pool.query('SELECT * FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0]
      const row = (await pool.query("SELECT * FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='provision'", [subscription.control_tenant_id])).rows[0]
      if (!row) throw new Error('fixture founding was not reserved')
      if (!options.original) {
        const attempt = randomUUID()
        const journal = stage ? { schemaVersion: 1, job: row.payload, attemptId: attempt, sequence: 1, stage } : null
        await pool.query("UPDATE shared_jobs SET state='running',lease_until=clock_timestamp()+interval '120 seconds',attempt_id=$2,fence=2,journal=NULL WHERE id=$1", [row.id, attempt])
        if (stage) await pool.query('INSERT INTO shared_job_events(job_id,attempt_id,fence,sequence,stage,evidence) VALUES($1,$2,2,1,$3,$4)', [row.id, attempt, stage, { observation: { state: 'absent' } }])
        await pool.query("UPDATE shared_jobs SET state='needs_intervention',lease_until=NULL,journal=$2 WHERE id=$1", [row.id, journal])
        await pool.query("UPDATE billing_source_subscriptions SET hold='founding_failed',held_since=now()-interval '2 hours' WHERE subscription_id=$1", [id])
      }
      const sourceState = { revision: snapshot.revision, deadline: new Date(Date.now() + 3_600_000) }
      const reader = { async getFoundingRetryEligibility(): Promise<FoundingRetryEligibility> {
        return { subscription_id: id, revision: sourceState.revision, allowed: true, reason: null,
          checked_at: new Date().toISOString(), retry_before: sourceState.deadline.toISOString() }
      } }
      let execution: {binding:FoundingExecutionBinding;grant:FoundingExecutionGrant;state:FoundingExecutionState}|undefined
      const executionActions:string[]=[]
      const adapter = physicalAdapter(row.payload.binding.database)
      Object.assign(adapter, reader)
      adapter.foundingExecution=async raw=>{
        const request=foundingExecutionRequestSchema.parse(raw)
        executionActions.push(request.action)
        if(request.binding.subscription_id!==id || request.binding.source_revision!==sourceState.revision)return {ok:false,reason:'conflict'}
        if(execution && (!sameExecutionBinding(request.binding,execution.binding) || ('grant' in request && !sameExecutionGrant(request.grant,execution.grant))))return {ok:false,reason:'conflict'}
        if(!execution){
          if(request.action!=='issue')return {ok:false,reason:'refused'}
          execution={binding:request.binding,grant:{execution_id:randomUUID(),generation:1,deadline_at:sourceState.deadline.toISOString().replace(/\.\d{3}Z$/,'Z')},state:'issued'}
        }
        if(['consume','publish','deliver','confirm'].includes(request.action) && execution.state!=='confirmed' && Date.now()>=Date.parse(execution.grant.deadline_at!))return {ok:false,reason:'expired'}
        const allowed:Record<typeof request.action,FoundingExecutionState[]>={issue:['issued','consumed','publishing','delivered','confirmed','closing','closed'],status:['issued','consumed','publishing','delivered','confirmed','closing','closed'],consume:['issued','consumed'],publish:['consumed','publishing'],deliver:['publishing','delivered'],confirm:['delivered','confirmed'],abort:['issued','consumed','publishing','delivered','closing','closed'],close:['closing','closed']}
        if(!allowed[request.action].includes(execution.state))return {ok:false,reason:'terminal'}
        const transitions:Partial<Record<typeof request.action,FoundingExecutionState>>={consume:'consumed',publish:'publishing',deliver:'delivered',confirm:'confirmed',abort:execution.state==='closed'?'closed':'closing',close:'closed'}
        const next=transitions[request.action]
        if(next)execution.state=next
        return {ok:true,...execution}
      }
      return { id: String(id), jobId: row.id as string, tenantId: subscription.control_tenant_id as string, actor: hostOperatorActor(),
        reader, adapter, sourceState, executionActions, payload: row.payload, config, root, pool }
    },
    async createOrdinary() {
      const actor = { issuer: vendorActorIssuer('founding-retry-ordinary'), actorUid: 7 }
      await vendorAccount(pool, ['sales_manager', 'operations'], actor.actorUid)
      const requestId = randomUUID()
      const catalog = (await pool.query("SELECT version FROM catalog_entries WHERE status='published' ORDER BY created_at DESC LIMIT 1")).rows[0]
      await transaction(pool, async client => {
        await requireOnboardingAuthority(client, actor)
        await reserveOnboarding(client, { runtime, actor, input: { request_id: requestId, name: 'Ordinary onboarding',
          catalog_version: catalog.version, catalog_tier: 'core', admin_name: 'Administrator', admin_login: 'ordinary@retry.test',
          slug: `ordinary${requestId.replaceAll('-', '').slice(0, 12)}`, reason: 'Ordinary job beside quarantined founding' } })
      })
      const published = await publishOnboarding(pool, config, actor, requestId)
      if (!published.job_id) throw new Error(`ordinary fixture was not queued: ${published.failure}`)
      const row = (await pool.query('SELECT * FROM shared_jobs WHERE id=$1', [published.job_id])).rows[0]
      return { jobId: row.id as string, tenantId: requestId, payload: row.payload, adapter: physicalAdapter(row.payload.binding.database) }
    },
    close: () => rm(root, { recursive: true, force: true }),
  }
}
