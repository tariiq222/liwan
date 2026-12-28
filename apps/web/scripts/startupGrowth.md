# Offline startup growth check

Run from a disposable experiment directory outside every Git checkout:

```sh
node /absolute/checkout/apps/web/scripts/startupGrowth.mjs generate /private/tmp/liwan-growth-overlay 100 22
```

This emits 78 deterministic synthetic applications (100 total minus 22 existing), each
with small metadata, a lazy query, a separate page, and Arabic/English locale payloads.
The destination must not exist and must have a real existing parent outside any Git
checkout; counts are bounded at 1000. Use a canonical path (on macOS `/tmp` and
`/var` are symlinks; `/private/tmp` is suitable). Nothing is copied into a checkout or overwritten.
Inspect the overlay, then copy its files into a **dedicated throwaway clean source
export**, refusing collisions (`cp -n` is insufficient if its skipped files go unnoticed).
Build that export with the same settings as the original and unexpanded candidate.
Do not copy it into a normal working checkout. Recount the real application manifests
and pass that number instead of 22 when it changes.

Record identical cold `/tasks` journeys on original, candidate and expanded candidate:
50 deterministic fixture rows, same browser/viewport/locale/capabilities, the same
filter, detail and back actions, isolated browser context per trial, and alternating
variant order. Record English separately from Arabic. Use an identical descriptive
`profile` string only when these conditions match. The analyzer cannot prove that a
recorder used the declared profile. Several trials are recommended; no wall-time
constancy is promised. Other desktop routes need their own browser checks.

Each NDJSON line is one successful sample:

```json
{"profile":"tasks-cold-50-desktop-v1","cold":true,"lang":"ar","trial":1,"ok":true,"errors":[],"ready":1000,"filter":90,"detail":120,"back":80,"files":[{"path":"/_nuxt/main.js","bytes":1234,"phase":"start","body":"recorded response text"}]}
```

`ready`, `filter`, `detail`, and `back` are milliseconds. `bytes` is the exact recorded
encoded response byte count (not rounded KB or body character count). Every response
needs a `phase`; use `start` for the cold startup phase. Every file needs either its
response text in `body` or its matching file below the supplied build public output.
The API also accepts Buffer/Uint8Array bodies. HTML/API responses normally require
inline bodies. The analyzer scans every supplied response, every phase and extension,
for `LOCALE_BOUNDARY_`, `QUERY_BOUNDARY_`, and `PAGE_BOUNDARY_`. These synthetic apps
must stay off-route for this journey. Missing bodies/assets, unsafe paths, symlinks,
failed browser samples, duplicate trials and incomparable profiles fail closed.
No network requests are made. Supply local test recordings only, without credentials.

```sh
node /absolute/checkout/apps/web/scripts/startupGrowth.mjs analyze expanded.ndjson /absolute/expanded/.output/public
node /absolute/checkout/apps/web/scripts/startupGrowth.mjs compare original.ndjson candidate.ndjson budget.json /absolute/original/.output/public /absolute/candidate/.output/public
node /absolute/checkout/apps/web/scripts/startupGrowth.mjs compare original.ndjson expanded.ndjson budget.json /absolute/original/.output/public /absolute/expanded/.output/public
```

Choose and record the explicit budget **before** evaluating measurements, for example:

```json
{"maxSlowdownPercent":25,"maxExtraBytes":32768}
```

Each matching profile/language cohort must have the same trial set. The report compares
medians for the four timings, startup encoded bytes and total encoded bytes. The byte
budget applies independently to both totals. Each timing must fit the percentage budget;
zero baselines allow only zero candidates (`slowdownPercent: null` denotes positive time
from a zero baseline). Any synthetic marker in either variant fails the comparison.
Exit status is 1 on a leak, budget overrun or invalid input. This checks the supplied
recordings, not live routes, source graph purity, production behavior or browser noise.

Reusable exports: `generateFixtures(options)`, `analyzeSamples(samples, {buildRoot})`,
and `compareProfiles(baselineAnalysis, candidateAnalysis, budget)`.
