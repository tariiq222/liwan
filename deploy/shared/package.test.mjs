import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { createGuard } from './guard.mjs'
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')

test('guard image includes all runtime import paths and unprivileged native Node24 entrypoint', () => {
  assert.equal(typeof createGuard, 'function')
  const docker = read('Dockerfile')
  assert.match(docker, /FROM node:24\.22\.1-alpine@sha256:[0-9a-f]{64}/)
  assert.match(docker, /USER node/)
  // Which files the image copies is checked against the real import closure by image-closure.test.mjs.
  // The bindings volume inherits node's ownership from this image path, so the relay can write it.
  assert.match(docker, /mkdir -p \/var\/lib\/liwan && chown node:node \/var\/lib\/liwan/)
  assert.match(docker, /HEALTHCHECK.*healthcheck.mjs/)
})
test('the shared Odoo config template never names a default database or trusts forwarding', () => {
  const config = read('../stack/odoo.conf.template')
  assert.match(config, /^dbfilter = \^%h\$$/m)
  assert.match(config, /^proxy_mode = False$/m)
  assert.match(config, /^list_db = False$/m)
  assert.doesNotMatch(config, /^db_name\s*=/m)
})
test('rate module is present in actual proxy build recipe and exactly the declared shared zones are wired', () => {
  const recipe = read('../proxy/Dockerfile')
  assert.match(recipe, /github\.com\/mholt\/caddy-ratelimit@v0\.1\.1-0\.20260612195517-5625512f24f6\n/)
  assert.match(recipe, /http.handlers.rate_limit/)
  const config = read('../stack/Caddyfile')
  const zones = ['liwan_auth', 'liwan_provider_hook', 'liwan_account', 'liwan_integration', 'liwan_api', 'liwan_api_session', 'liwan_public_appointments_ip', 'liwan_queue_pairing', 'liwan_odoo_image', 'liwan_odoo', 'liwan_public_site', 'liwan_demo', 'liwan_websocket', 'liwan_web', 'liwan_tiktok']
  const declared = [...config.matchAll(/^\s*zone\s+(\S+)\s*\{/gm)].map(match => match[1])
  assert.equal(declared.length, zones.length)
  for (const name of zones) assert.equal(declared.filter(zone => zone === name).length, 1, name)
  assert.match(config, /respond @privateToken 403/)
  assert.match(config, /respond @privateRevision 403/)
  assert.match(config, /respond @forgedClientAddress 403/)
  assert.doesNotMatch(config, /Signup/i)
  assert.doesNotMatch(config, /forgedForwarding/)
  assert.doesNotMatch(config, /request_header -X-Liwan-/)
  assert.match(config, /reverse_proxy guard:8080/)
  assert.match(config, /reverse_proxy tiktok-relay:8090/)
  assert.match(config, /handle \/tiktok\/\*/)
  assert.match(config, /\{\$LIWAN_TIKTOK_RELAY_HOST:invalid\.invalid\}/)
  assert.doesNotMatch(config, /reverse_proxy (?:odoo|web):/)
  const webZone = config.split('zone liwan_web {')[1].split('}')[0]
  // The built web image serves only /_nuxt/*, /_i18n/* (Nitro route
  // /_i18n/:hash/:locale/messages.json), /fonts/*, /favicon.ico, /robots.txt.
  // There is no /i18n/* route, so it must NOT be exempted (r2 verification).
  for (const p of ['/_nuxt/*', '/_i18n/*', '/fonts/*', '/favicon.ico', '/robots.txt']) {
    assert.ok(webZone.includes(p), `liwan_web must exempt ${p}`)
  }
  assert.ok(!webZone.includes('/i18n/*'), 'liwan_web must not exempt the nonexistent /i18n/* prefix')
})
test('F5 rate matchers: version probe leaves auth, images keep a limited zone, auth stays 20/min', () => {
  const config = read('../stack/Caddyfile')
  const zone = n => config.split(`zone liwan_${n} {`)[1].split('\n\t\t\t}')[0]
  assert.match(zone('auth'), /path \/api\/auth\/\* \/api\/v1\/auth\/\* \/web\/session\/\* \/web\/login/)
  assert.match(zone('auth'), /not path \/web\/session\/get_session_info\n/)
  assert.match(zone('auth'), /events 20\n/)
  assert.match(zone('odoo_image'), /path \/web\/image\/\* \/web\/binary\/company_logo/)
  assert.match(zone('odoo_image'), /events 1200\n/)
  assert.match(zone('odoo'), /not path \/web\/session\/\* \/web\/login \/web\/image\/\* \/web\/binary\/company_logo/)
  assert.match(zone('odoo'), /events 600\n/)
  assert.doesNotMatch(config, /\/web\/(?:assets|static|content)/)
})
test('health probe uses only loopback TCP with timeout and fails invalid configuration silently', () => {
  const script = read('healthcheck.mjs')
  assert.match(script, /127\.0\.0\.1/)
  assert.match(script, /setTimeout\(2000\)/)
  assert.doesNotMatch(script, /fetch\(|http\.request|session_id/)
  const result = spawnSync(process.execPath, [new URL('healthcheck.mjs', import.meta.url).pathname], { env: { ...process.env, LIWAN_GUARD_PORT: 'invalid' }, encoding: 'utf8' })
  assert.equal(result.status, 1); assert.equal(result.stdout, ''); assert.equal(result.stderr, '')
})
test('all executable MJS files parse without opening a listener', () => {
  for (const file of ['guard.mjs', 'start.mjs', 'healthcheck.mjs', 'tiktok-relay.mjs', 'registry-recover.mjs']) {
    const result = spawnSync(process.execPath, ['--check', new URL(file, import.meta.url).pathname], { encoding: 'utf8' })
    assert.equal(result.status, 0, result.stderr)
  }
})
