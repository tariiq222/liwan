# Former tooling server and historical Openship placement

The Contabo server (`158.220.75.44`) was cancelled on 2026-12-11. Nothing runs on it: Sentry, the registry that served
Sentry's images and the old Openship panel went with it, and `sentry.liwanos.com` was removed from DNS. The owner chose
GlitchTip on the staging host for error tracking; it is not recorded as installed. The last recorded panel placement was the customer production host (see the historical record below); this is not a new placement decision or fresh runtime verification. Source, CI, image build and release live on GitHub only (owner
decision 2026-11-21, see
[integration-rules.md](../agents/integration-rules.md#from-task-branch-to-each-environment-owner-decision-2026-11-21)).
The [approved 2026-12-29 topology](environment-bringup.md#liwan-topology) adds the dedicated ARM company/primary-CP role to the two Jeddah x86 customer and on-demand isolated test/acceptance roles. The complete public 24-hour demo is separately planned beside the website at OVH in isolated services, with future hosting flexibility and gated deployment/transfer; it is not a permanent staging responsibility. Existing Riyadh storage is the encrypted off-host backup destination for DB/files/config and CP recovery. The owner's machine remains development. No new tooling host, resource or live move is authorized. This page is a record, not a release or deployment approval. The release command is in
[`deploy/release/README.md`](../../deploy/release/README.md); this page does not repeat it.

No self-hosted GitHub runner is registered for the repository while it is public: a pull request from a fork could run
code on one. Builds run on GitHub-hosted runners. No production credential exists on GitHub.

## Historical panel placement (not a new runtime check)

On 2026-11-21 Openship moved from the Contabo host to the old arm64 `liwanos-staging` (fresh install of Openship 1.0.1,
compose mode, `openship.liwanos.com`). The later record places it on `liwanos-prod-x86` (80.225.72.68; its edge owns 80 and 443 there,
and in the panel "This Server" is production). The staging host `liwanos-staging-x86` (130.110.115.15) is an SSH server
entry in it, and it runs its own `openship-edge` container in front of the staging stack, which routes to loopback
`127.0.0.1:18080` and which the panel manages over SSH, certificates included. The panel holds the tracked project for
the staging name `stg.liwanos.com` (domains, certificates and the job hook only; never deploy or save it) and the job
`liwan-staging-release`; production's own release job does not exist yet. On the production host its CLI is
`sudo -H openship --local ...`. The rows to install and wire it are in
[environment-bringup.md](environment-bringup.md) (section A and the production sections).

## Removed on 2026-11-21

The development environment was deleted on the owner's word: its stack, volumes, networks, images, host users, units
and firewall rules, its DNS records, its Openship project and jobs, its Turnstile widget and the two
`LIWAN_DEVELOPMENT_HOOK_*` repository secrets.

The old self-hosted git service of the earlier plan was removed after a check that `main` and the six release tags
matched GitHub and that it held no issues or pull requests. The `git` DNS record of `liwanos.com` was removed with it.
Not recoverable: the two small repositories that existed only there (a hand-installed copy of the publish workflow and
a CI trial), the run logs and the images built there.

## Pending records

These historical pending items have no completion evidence on this page; verify their actual state before acting:

- The old Cloudflare DNS token `openship-liwanos-dns01`, which only the owner can delete.
- GlitchTip on the staging host (chosen, not installed).
- The `release/**` tag ruleset ([environment-bringup.md](environment-bringup.md) A0.2). The ten private GHCR packages
  exist (A0.1).
- Role-specific bring-up and acceptance for the approved topology, preserving current release/fallback safety; the older production checklist and after-release steps ([environment-bringup.md](environment-bringup.md) section C).
