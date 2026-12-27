// Repeatable capacity drill (H12) against the deployed LiwanOS stack through its edge.
//
// Modes (MODE env):
//   anonymous  GET /api/v1/branding
//   signed-in  GET /api/v1/me and /api/v1/notifications (picked at random)
//   mixed      signed-in stepped concurrency alongside a steady anonymous probe lane
//
// The signed-in load is spread over a pool of SESSIONS sessions signed in by setup() for the one drill user.
// TENANT_HOST and the DRILL_* sign-in inputs come from the environment with no default.
import http from 'k6/http';
import exec from 'k6/execution';
import { Counter, Trend } from 'k6/metrics';

function requiredEnv(name) {
  const value = (__ENV[name] || '').trim();
  if (!value) {
    throw new Error(`capacity drill: ${name} is required (export ${name}=...)`);
  }
  return value;
}

function parsePositiveInt(name, raw) {
  const text = String(raw).trim();
  if (!/^\d+$/.test(text)) {
    throw new Error(`capacity drill: ${name} must be a positive integer, got "${raw}"`);
  }
  const value = Number(text);
  if (value < 1) {
    throw new Error(`capacity drill: ${name} must be a positive integer, got "${raw}"`);
  }
  return value;
}

function parseSteps(raw) {
  const parts = String(raw).split(',').map((s) => s.trim()).filter(Boolean);
  if (parts.length === 0) {
    throw new Error('capacity drill: STEPS must contain at least one concurrency level');
  }
  const seen = new Set();
  return parts.map((part) => {
    const vus = parsePositiveInt('STEPS', part);
    if (seen.has(vus)) {
      throw new Error(`capacity drill: STEPS contains duplicate level ${vus}`);
    }
    seen.add(vus);
    return vus;
  });
}

const VALID_MODES = ['anonymous', 'signed-in', 'mixed'];
const MODE = (__ENV.MODE || 'anonymous').trim();
if (!VALID_MODES.includes(MODE)) {
  throw new Error(`capacity drill: MODE must be one of ${VALID_MODES.join(', ')}, got "${MODE}"`);
}
const NEEDS_AUTH = MODE === 'signed-in' || MODE === 'mixed';

const BASE = (__ENV.BASE || 'http://127.0.0.1:18080').trim().replace(/\/+$/, '');
const TENANT_HOST = requiredEnv('TENANT_HOST');
const STEPS = parseSteps(__ENV.STEPS || '1,4,8,16,32,68,100');
const STEP_S = parsePositiveInt('STEP_S', __ENV.STEP_S || '25');
const GAP_S = 5;
const GRACEFUL_STOP_S = 3;
// The anonymous lane of the mixed mode stays small: it probes latency and adds no load of its own.
const ANON_PROBE_VUS = 2;

const DRILL_LOGIN = NEEDS_AUTH ? requiredEnv('DRILL_LOGIN') : '';
const DRILL_PASSWORD = NEEDS_AUTH ? requiredEnv('DRILL_PASSWORD') : '';
const DRILL_DEVICE_TOKEN = NEEDS_AUTH ? requiredEnv('DRILL_DEVICE_TOKEN') : '';
// The web server gives each verified session its own budget: 300 calls at once, then 5 a second. The load rotates over
// this many sessions, so at the ~100 calls a second measured on 2026-12-25 (highest default step, 100 virtual users)
// each session makes about 1.6 a second, and it stays under 5 until the whole box serves 320 a second.
const DEFAULT_SESSIONS = 64;
const SESSIONS = parsePositiveInt('SESSIONS', __ENV.SESSIONS || String(DEFAULT_SESSIONS));

// Fixed 128-address X-Forwarded-For pool. Never generate a random or fresh address per
// request: the edge's Caddy rate limiter keeps a buffer per distinct client address, and
// a run with a new address per request exhausted the edge container's memory on 2026-12-25.
const CLIENT_IPS = Array.from({ length: 128 }, (_, i) => `10.20.0.${i + 1}`);
// A sign-in is two credential calls and the edge allows 20 a minute for each address: one address of the pool for each
// session keeps every address far below that.
if (SESSIONS > CLIENT_IPS.length) {
  throw new Error(`capacity drill: SESSIONS must be at most ${CLIENT_IPS.length}, got ${SESSIONS}`);
}

// Browser-facing cookie names enforced by the shared edge guard (deploy/shared/guard.mjs).
const SESSION_COOKIE = '__Host-session_id';
const DEVICE_COOKIE = '__Host-liwan_device';

const ANON_PATH = '/api/v1/branding';
const SIGNED_IN_PATHS = ['/api/v1/me', '/api/v1/notifications'];

const STEP_ORDER = [];
const STEP_METRICS = {};
const scenarios = {};

function registerStep(id, execFn, vus, startTimeS) {
  scenarios[id] = {
    executor: 'constant-vus',
    exec: execFn,
    vus,
    duration: `${STEP_S}s`,
    startTime: `${startTimeS}s`,
    gracefulStop: `${GRACEFUL_STOP_S}s`,
  };
  STEP_ORDER.push(id);
  STEP_METRICS[id] = {
    dur: new Trend(`step_${id}_ms`, true),
    reqs: new Counter(`step_${id}_reqs`),
    s200: new Counter(`step_${id}_s200`),
    s429: new Counter(`step_${id}_s429`),
    rateLimited: new Counter(`step_${id}_rate_limited`),
    s502: new Counter(`step_${id}_s502`),
    s5xx: new Counter(`step_${id}_s5xx`),
    sother: new Counter(`step_${id}_sother`),
  };
}

STEPS.forEach((vus, index) => {
  const startTimeS = index * (STEP_S + GAP_S);
  if (MODE === 'anonymous') {
    registerStep(`anon_${vus}`, 'runAnon', vus, startTimeS);
  } else if (MODE === 'signed-in') {
    registerStep(`signed_${vus}`, 'runSignedIn', vus, startTimeS);
  } else {
    registerStep(`signed_${vus}`, 'runSignedIn', vus, startTimeS);
    registerStep(`anon_${vus}`, 'runAnon', ANON_PROBE_VUS, startTimeS);
  }
});

// No thresholds: every step runs to completion so the table captures saturation and errors.
export const options = {
  scenarios,
  // setup() signs the sessions in one after another.
  setupTimeout: '5m',
  summaryTrendStats: ['med', 'p(95)', 'max'],
};

// Rotates over a pool by virtual user number and iteration, so even a one-user step spreads its calls over all of it.
function rotate(pool) {
  return pool[(__VU - 1 + __ITER) % pool.length];
}

function responseCookie(res, name) {
  const entries = res.cookies[name];
  return entries && entries.length > 0 ? entries[entries.length - 1].value : null;
}

// The edge's own refusals carry no JSON body.
function jsonBody(res) {
  try {
    return res.json();
  } catch (_) {
    return null;
  }
}

// One full sign-in of the drill user: password, then the remembered device. Any failure aborts the run.
function signIn(index) {
  const fail = (reason) => {
    throw new Error(`capacity drill: sign-in ${index + 1} of ${SESSIONS} failed: ${reason}`);
  };
  const headers = {
    Host: TENANT_HOST,
    Origin: `https://${TENANT_HOST}`,
    'Content-Type': 'application/json',
    'X-Forwarded-Proto': 'https',
    'X-Forwarded-For': CLIENT_IPS[index],
  };

  // Step 1: password step opens a pending pre-session (`__Host-session_id`).
  // A fresh CookieJar per call keeps k6 from sending duplicate session cookies.
  const loginRes = http.post(
    `${BASE}/api/auth/login`,
    JSON.stringify({ login: DRILL_LOGIN, password: DRILL_PASSWORD }),
    { headers, jar: new http.CookieJar(), timeout: '30s' },
  );
  if (loginRes.status !== 200) {
    fail(`POST /api/auth/login answered ${loginRes.status}`);
  }
  const preSession = responseCookie(loginRes, SESSION_COOKIE);
  if (!preSession) {
    fail(`POST /api/auth/login did not set ${SESSION_COOKIE}`);
  }
  const loginBody = jsonBody(loginRes);
  if (loginBody && loginBody.ok === true) {
    return preSession;
  }

  // Step 2: finish the second step with the remembered-device cookie instead of an OTP code. The token is not rotated
  // by its use, so the same one finishes every sign-in.
  const deviceRes = http.post(
    `${BASE}/api/auth/device`,
    JSON.stringify({}),
    {
      headers: {
        ...headers,
        Cookie: `${SESSION_COOKIE}=${preSession}; ${DEVICE_COOKIE}=${DRILL_DEVICE_TOKEN}`,
      },
      jar: new http.CookieJar(),
      timeout: '30s',
    },
  );
  if (deviceRes.status !== 200) {
    fail(`POST /api/auth/device answered ${deviceRes.status}`);
  }
  // Finishing the second step rotates the session, so the pre-session cookie is not a signed-in one.
  const session = responseCookie(deviceRes, SESSION_COOKIE);
  if (!session) {
    fail(`POST /api/auth/device did not set ${SESSION_COOKIE}`);
  }
  return session;
}

export function setup() {
  if (!NEEDS_AUTH) return { sessionCookies: [] };
  return { sessionCookies: Array.from({ length: SESSIONS }, (_, index) => signIn(index)) };
}

function record(res) {
  const step = STEP_METRICS[exec.scenario.name];
  if (!step) return;
  step.reqs.add(1);
  step.dur.add(res.timings.duration);
  const code = res.status;
  if (code === 200) {
    step.s200.add(1);
  } else if (code === 429) {
    // The web server's per-session budget names itself; every other 429 (edge, admission) is counted apart.
    const body = jsonBody(res);
    if (body && body.data && body.data.code === 'rate_limited') {
      step.rateLimited.add(1);
    } else {
      step.s429.add(1);
    }
  } else if (code === 502) {
    step.s502.add(1);
  } else if (code >= 500 && code < 600) {
    step.s5xx.add(1);
  } else {
    step.sother.add(1);
  }
}

export function runAnon() {
  const res = http.get(`${BASE}${ANON_PATH}`, {
    headers: {
      Host: TENANT_HOST,
      'X-Forwarded-Proto': 'https',
      'X-Forwarded-For': rotate(CLIENT_IPS),
    },
    tags: { step: exec.scenario.name },
    timeout: '30s',
  });
  record(res);
}

export function runSignedIn(data) {
  const path = SIGNED_IN_PATHS[Math.floor(Math.random() * SIGNED_IN_PATHS.length)];
  const res = http.get(`${BASE}${path}`, {
    headers: {
      Host: TENANT_HOST,
      'X-Forwarded-Proto': 'https',
      'X-Forwarded-For': rotate(CLIENT_IPS),
      // k6 does not persist cookies across iterations, so pass a captured session explicitly.
      Cookie: `${SESSION_COOKIE}=${rotate(data.sessionCookies)}`,
    },
    tags: { step: exec.scenario.name },
    timeout: '30s',
  });
  record(res);
}

function metricCount(data, name) {
  const metric = data.metrics && data.metrics[name];
  return (metric && metric.values && metric.values.count) || 0;
}

function metricTrend(data, name) {
  const metric = data.metrics && data.metrics[name];
  return (metric && metric.values) || {};
}

function fmtNum(value, decimals) {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(decimals) : '-';
}

export function handleSummary(data) {
  const headers = ['step', 'reqs', 'ok/s', 'med_ms', 'p95_ms', 'max_ms', '200', '429', 'rate_limited', '502', '5xx', 'other'];
  const rows = STEP_ORDER.map((id) => {
    const reqs = metricCount(data, `step_${id}_reqs`);
    const s200 = metricCount(data, `step_${id}_s200`);
    const s429 = metricCount(data, `step_${id}_s429`);
    const rateLimited = metricCount(data, `step_${id}_rate_limited`);
    const s502 = metricCount(data, `step_${id}_s502`);
    const s5xx = metricCount(data, `step_${id}_s5xx`);
    const sother = metricCount(data, `step_${id}_sother`);
    const dur = metricTrend(data, `step_${id}_ms`);
    return [
      id,
      String(reqs),
      fmtNum(s200 / STEP_S, 1),
      fmtNum(dur.med, 1),
      fmtNum(dur['p(95)'], 1),
      fmtNum(dur.max, 1),
      String(s200),
      String(s429),
      String(rateLimited),
      String(s502),
      String(s5xx),
      String(sother),
    ];
  });

  const widths = headers.map((h, col) =>
    Math.max(h.length, ...rows.map((r) => r[col].length)),
  );
  const formatRow = (cols) =>
    cols.map((val, col) => (col === 0 ? val.padEnd(widths[col]) : val.padStart(widths[col]))).join('  ');

  const lines = [
    `capacity drill | mode=${MODE} base=${BASE} host=${TENANT_HOST} step_s=${STEP_S} steps=${STEPS.join(',')}${NEEDS_AUTH ? ` sessions=${SESSIONS}` : ''}${MODE === 'mixed' ? ` anon_vus=${ANON_PROBE_VUS}` : ''}`,
    formatRow(headers),
    widths.map((w) => '-'.repeat(w)).join('  '),
    ...rows.map(formatRow),
  ];

  return { stdout: `${lines.join('\n')}\n` };
}
