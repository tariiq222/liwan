Local acceptance run of a single-company FreeSWITCH cell: copy `env.example` to `env` (mode 600). Proves the cell
starts (`volumes-init`, `cell-db`, `freeswitch`, `pbx-agent`), `mod_xml_curl` and ESL connect over `telephony_internal`,
and `pbx-agent` serves `/health`. Trunk, coturn and real external media stay unproven locally.

The base Compose prepares its own volumes: the one-shot `volumes-init` service hands the recordings, FreeSWITCH logs,
FreeSWITCH state (`db`) and agent-queue volumes to uid/gid 10002 before FreeSWITCH and `pbx-agent` start, so there is
no manual `docker volume create`/`chown` step. FreeSWITCH and `pbx-agent` then run non-root with all capabilities
dropped, and the base healthchecks apply.

```sh
docker build -t liwan-pbx-agent:local apps/pbx-agent
python3 -B deploy/telephony/render.py --env deploy/telephony/local/env --out /tmp/tl-local --force
docker compose -f /tmp/tl-local/compose.yml -f deploy/telephony/compose.local.yml --env-file deploy/telephony/local/env up -d
curl http://127.0.0.1:8601/health
# The test page points at ws://localhost:5066/ws locally: the browser reaches FreeSWITCH's plain WebSocket listener on
# 5066, which the shared Caddy edge terminates as wss://<tenant>.<domain>/ws in a deployment. 5066 answers on 127.0.0.1
# and ::1 alike so macOS Chrome (which resolves localhost to ::1) connects cleanly.
docker compose -f /tmp/tl-local/compose.yml -f deploy/telephony/compose.local.yml --env-file deploy/telephony/local/env down -v
```
