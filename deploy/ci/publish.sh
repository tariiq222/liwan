#!/usr/bin/env bash
# Publish stage: build the production images natively for linux/amd64 and linux/arm64, scan them, and only then write
# them to the private GitHub container registry (ghcr.io) with the release document of the commit. Run by
# .github/workflows/publish.yml for a release/19.0.X.Y.Z tag only; the owned images and how they are built come from
# deploy/production-images.json. Customers run linux/amd64 and the Liwan host may run linux/arm64 (owner decision
# 2026-12-22), so every release publishes both. Each platform is built by its own leg on a runner of that architecture
# (nothing is emulated); a leg takes its platform from the machine it runs on. The document, under liwan-release:<commit>,
# records both platforms for every image and is written only after both legs pushed. The amd64 tags are `<image>:<commit>`
# (as before arm64 existed) and the arm64 tags are `<image>:<commit>-arm64`; no index joins them.
# A vendor image (a build whose reference ends in -vendor, once one is released) is its customer image plus the vendor layer,
# built from the same commit with the same arguments in the `vendor` stage of the same Dockerfile (`target` of its `builds`
# entry). It is built, scanned, pushed and recorded like every other image, in the one release document.
#   plan           print the images and the registry; touches nothing (local inspection)
#   packages       refuse unless every package this run pushes to (the images and liwan-release) already exists in
#                  the registry and is private; the workflow never creates one (check, push and release run it first)
#   login          sign in to the registry host with GITHUB_TOKEN (read from the environment, passed on stdin)
#   verify-ci SHA  verify full main CI and the migration versions for the clean checkout of SHA before tagging, with every
#                  release tag fetched; read-only
#   check          decide what this run does and write it as `state=` to $GITHUB_OUTPUT: `published` (the document of
#                  the commit is final, see below: nothing is rebuilt, so the digests a host may have pulled stay
#                  valid and notification still requires check-staging) or `build`. The ref must be a release tag
#                  whose commit is in origin/main, the full ci run of that commit on main must be green, and its
#                  migration versions must run on a database left by any earlier release tag
#   build          build every image for the platform of this machine (uname -m: x86_64 is linux/amd64, aarch64 or
#                  arm64 is linux/arm64, any other machine is refused) into the local daemon (nothing reaches the
#                  registry), then smoke-check and scan them with deploy/ci/image.sh (the same images, tagged locally)
#   push           only after build passed: push each image under the tag of this machine's platform and check the tag
#                  holds exactly what was pushed
#   release        compute the expected map itself (every published image on both platforms) and read the tag of each
#                  entry: a missing tag, a digest whose os/architecture is not the platform it would be recorded under,
#                  or two equal digests of one image stop the run before anything is written. Then write the release
#                  document (deploy/ci/lib/release_manifest.py) and push it as <registry>/liwan-release:<commit>, a
#                  scratch linux/amd64 image holding exactly one file, /release.json. `platforms` records both digests
#                  of every image; `images` names the linux/amd64 digest.
#   check-staging  read back the published document and current remote highest tag; refuse unless it is an explicitly
#                  reviewed, compatible online web-only release with both platforms and the exact supported image set.
#                  This step has no hook credentials. Current generated maintenance documents are held.
# A document is final once a host could use it: valid for the commit and recording linux/amd64, the platform of the
# carrier image. A final document is never rebuilt or rewritten, whichever platforms it records (one written before arm64
# was added records amd64 alone and stays as it is; it needs a new commit to gain arm64). A host requires only its own
# platform (deploy/release/source.py). A document that is readable but not valid for the commit, or does not record amd64,
# is not final and is replaced. A carrier that cannot be read from the registry, including one without a linux/amd64 image
# (fetch_document asks for that platform: every carrier published when the build was arm64 only has no amd64 image), stops
# the run, because the document might be final. Use one release tag per commit: a later run overwrites the tags.
# Because the tags are written only after the scan, a failed scan leaves no unscanned image in the registry.
# Docker comes from the environment; nothing here names a socket. The job token is read from the environment and never
# placed in an argument.
set -euo pipefail
export LC_ALL=C  # [0-9] below means the ASCII digits only
cd "$(dirname "$0")/.."/..
# The platform of the release document image, of `images` in the document and of the finality check: every host and every
# published document has it. The platforms every release publishes, one native build leg each.
PRIMARY_PLATFORM=linux/amd64
PLATFORMS=(linux/amd64 linux/arm64)

# One tab-separated line per published image: registry image, reference, local name for image.sh,
# Dockerfile, context, NAME=value build arguments, Dockerfile target stage, empty for the last (see
# deploy/image_pins.py --print-builds). CI-only builds are left out.
builds() { python3 -B deploy/image_pins.py --print-builds | awk -F'\t' '$1 != "-"'; }
registry() { builds | head -n 1 | cut -d/ -f1,2; }
fail() { echo "publish: $*" >&2; exit 1; }
set_output() { [ -z "${GITHUB_OUTPUT:-}" ] || printf '%s=%s\n' "$1" "$2" >> "$GITHUB_OUTPUT"; }
require_ref() {
  # The same tag form as deploy/release/source.py: three numbers, ASCII digits, no leading zero.
  [[ "$GITHUB_REF" =~ ^refs/tags/release/19\.0\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] \
    || fail "images are published from release/19.0.X.Y.Z tags only, not $GITHUB_REF"
}
# The platform this machine builds, from its own architecture and never from an input: the images are built natively,
# never emulated.
build_platform() {
  local machine
  machine="$(uname -m)"
  case "$machine" in
    x86_64) printf 'linux/amd64' ;;
    aarch64|arm64) printf 'linux/arm64' ;;
    *) fail "cannot build on a $machine machine: the images are built natively for ${PLATFORMS[*]}, which needs an x86_64 or aarch64 machine" ;;
  esac
}
# The registry tag of an image for a platform: <commit> for amd64, <commit>-arm64 for arm64 (no index joins them).
platform_tag() {
  case "$2" in
    "$PRIMARY_PLATFORM") printf '%s:%s' "$1" "$GITHUB_SHA" ;;
    *) printf '%s:%s-%s' "$1" "$GITHUB_SHA" "${2#linux/}" ;;
  esac
}
require_in_main() {
  [[ "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ ]] || fail "the release commit must be a full SHA"
  git rev-parse --verify --quiet origin/main > /dev/null || fail "origin/main is not fetched: check out with the full history"
  git merge-base --is-ancestor "$GITHUB_SHA" origin/main || fail "$GITHUB_SHA is not in main"
}
# The latest push or manual run of main for the exact commit must have a single, fully
# successful attempt with every job of a full run (deploy/ci/lib/ci_gate.py). Read the
# run list again after fetching jobs: a new run or attempt may have started while the
# jobs request was in flight.
require_full_ci() {
  local url runs selected run attempt jobs answer
  [ "${GITHUB_REPOSITORY:-}" = tariiq222/liwan ] || fail "full CI evidence must come from tariiq222/liwan"
  [ -n "${GITHUB_TOKEN:-}" ] || fail "GITHUB_TOKEN must allow reading Actions"
  url="https://api.github.com/repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/runs?head_sha=$GITHUB_SHA&branch=main&per_page=100"
  runs="$(api "$url")" || fail "cannot read the ci runs of $GITHUB_SHA from the GitHub API"
  selected="$(python3 -B deploy/ci/lib/ci_gate.py select --sha "$GITHUB_SHA" --runs <(printf '%s' "$runs"))" || fail "$selected"
  read -r run attempt <<< "$selected"
  jobs="$(api "https://api.github.com/repos/$GITHUB_REPOSITORY/actions/runs/$run/attempts/$attempt/jobs?per_page=100")" \
    || fail "cannot read the jobs of ci run $run attempt $attempt from the GitHub API"
  runs="$(api "$url")" || fail "cannot confirm the latest ci run of $GITHUB_SHA from the GitHub API"
  answer="$(python3 -B deploy/ci/lib/ci_gate.py verify --sha "$GITHUB_SHA" --runs <(printf '%s' "$runs") \
    --jobs <(printf '%s' "$jobs"))" || fail "$answer"
  echo "publish: $answer"
}
# A main run compares migration versions with the previous head of main only, and a newer merge may cancel that run, so
# they are compared again with every release tag before the commit, never a tag on it. The newest tag alone is not
# enough: a tag that was refused or never served stays in git and already carries the violation it was refused for. The
# guard reads the working tree, so call this after require_full_ci, which refuses any checkout but a clean one of the commit.
require_release_migrations() {
  local tags tag count=0
  tags="$(git tag --merged "$GITHUB_SHA^1" --list 'release/19.0.*' --sort=-v:refname)" \
    || fail "cannot list the release tags before $GITHUB_SHA"
  if [ -z "$tags" ]; then
    echo "publish: no release tag before $GITHUB_SHA: no earlier release to compare the migration versions with"
    return 0
  fi
  for tag in $tags; do
    python3 -B tools/migration_guard.py --base "refs/tags/$tag" \
      || fail "the migration versions of $GITHUB_SHA do not hold against the earlier release tag $tag"
    count=$((count + 1))
  done
  echo "publish: the migration versions hold against every earlier release tag ($count checked)"
}
verify_ci() {
  [ "$#" -eq 1 ] || fail "usage: publish.sh verify-ci SHA"
  local GITHUB_SHA="$1"
  require_in_main
  require_full_ci
  require_release_migrations
}
manifest_digest() { docker buildx imagetools inspect "$1" --format '{{json .Manifest}}' | python3 -c 'import json, sys; print(json.load(sys.stdin)["digest"])'; }
# The os/architecture (for example linux/arm64) of the single-platform image $1 (image@digest), read from the registry.
image_platform() {
  docker buildx imagetools inspect "$1" --format '{{json .Image}}' \
    | python3 -c 'import json, sys; config = json.load(sys.stdin); print(config["os"] + "/" + config["architecture"])'
}
metadata_digest() { python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["containerimage.digest"])' "$1"; }
# /release.json of a release document image, on stdout: a scratch image has no command, so it is created, not run, for
# $PRIMARY_PLATFORM, the platform of the carrier this script writes. The registry's current content is always read
# (--pull always): an image already in the local store is not refreshed by a `buildx --push`, and a stale copy would
# hide the document this run just wrote or another run replaced. Every step is checked, because callers run it where
# errexit is off.
fetch_document() {
  local id status=0
  id="$(docker create --platform "$PRIMARY_PLATFORM" --pull always "$1" /release.json)" || return 1
  docker cp "$id:/release.json" - | tar -xOf - || status=1
  docker rm "$id" > /dev/null || status=1
  return "$status"
}
# The platforms map (reference -> {platform: digest}) of a release document file for $GITHUB_SHA, as JSON on stdout.
read_platforms() { PYTHONPATH=. python3 -B deploy/ci/lib/release_manifest.py --read "$1" --commit "$GITHUB_SHA"; }
# 0 if the release document image $1 exists, 1 if the registry says it is not there; any other answer (denied, network)
# is a hard failure, never read as "no document".
anchor_exists() {
  local output
  if output="$(docker buildx imagetools inspect "$1" --format '{{json .Manifest}}' 2>&1)"; then return 0; fi
  grep -qiE 'not found|manifest unknown' <<< "$output" || fail "cannot tell whether $1 exists: $output"
  return 1
}
# The GitHub API for this repository. The job token comes from the environment through a config file, so it never
# reaches an argument or a log.
api() {
  curl -fsS --max-time 60 --config <(printf 'header = "Authorization: Bearer %s"\n' "$GITHUB_TOKEN") \
    -H 'Accept: application/vnd.github+json' "$@"
}
# The visibility the GitHub packages API reports for one container package of the registry owner; empty on any failure.
package_visibility() {
  api "https://api.github.com/users/${1%%/*}/packages/container/$2" 2> /dev/null \
    | python3 -c 'import json, sys; print(json.load(sys.stdin).get("visibility", ""))' 2> /dev/null || true
}
# 0 if every reference of the platforms file $1 records $PRIMARY_PLATFORM.
covers_platform() {
  python3 -c '
import json, sys
platforms = json.load(open(sys.argv[1]))
sys.exit(0 if platforms and all(sys.argv[2] in each for each in platforms.values()) else 1)' "$1" "$PRIMARY_PLATFORM"
}
# BuildKit v0.18.2, pinned by the digest of its multi-arch index.
BUILDKIT_IMAGE="moby/buildkit:v0.18.2@sha256:86c0ad9d1137c186e9d455912167df20e530bdf7f7c19de802e892bb8ca16552"
use_builder() {
  docker buildx rm --force liwan-publish >/dev/null 2>&1 || true
  docker buildx create --name liwan-publish --driver docker-container --driver-opt "image=$BUILDKIT_IMAGE" --use >/dev/null
}

plan() {
  echo "registry: $(registry)"
  builds | while IFS=$'\t' read -r image reference _ dockerfile context args target; do
    echo "image: $image (docker build -f $dockerfile $context; args: ${args:-none}; target: ${target:-last stage})"
  done
}

# 0 if the release document of this commit already exists and is final (see the header): pushing or writing again would
# replace what the document names.
document_final() {
  local work anchor final=1
  anchor="$(registry)/liwan-release:$GITHUB_SHA"
  anchor_exists "$anchor" || return 1
  work="$(mktemp -d)"
  fetch_document "$anchor" > "$work/document.json" || fail "cannot read $anchor: a document that may be final is not replaced"
  if read_platforms "$work/document.json" > "$work/platforms.json" && covers_platform "$work/platforms.json"; then
    final=0
  else
    echo "publish: $anchor is not a valid document recording $PRIMARY_PLATFORM: it is replaced" >&2
  fi
  rm -rf "$work"
  return "$final"
}
# After writing the document: the registry must hold exactly the map this run wrote (every reference, both platforms, the
# digests of the file $2: reference, image, platform, digest per line). The workflow serializes the runs of one commit, so
# this guards against anything else replacing the document between the write and now; a run that finds another document
# fails here, and its re-run repairs it.
verify_written() {
  local work
  work="$(mktemp -d)"
  fetch_document "$1" > "$work/document.json"
  read_platforms "$work/document.json" > "$work/platforms.json"
  python3 -c '
import json, sys
expected = {}
for line in open(sys.argv[1]):
    reference, _, platform, digest = line.rstrip("\n").split("\t")
    expected.setdefault(reference, {})[platform] = digest
sys.exit(0 if json.load(open(sys.argv[2])) == expected else 1)' "$2" "$work/platforms.json" || fail "$1 does not hold the digests this run wrote: another run replaced the document; re-run this job"
  rm -rf "$work"
}

# Fail closed: the repository is public and the images are not. A package first created by a push may come out public,
# so the owner creates every package by hand as private; anything but a confirmed `private` stops the run.
packages() {
  local owner name visibility
  [ -n "${GITHUB_TOKEN-}" ] || fail "GITHUB_TOKEN must hold the registry token"
  owner="$(registry)"
  owner="${owner#*/}"
  for name in $( { builds | awk -F'\t' '{ print $2 }'; echo liwan-release; } | sort -u); do
    visibility="$(package_visibility "$owner" "$name")"
    [ "$visibility" = private ] || fail "package $name of $owner is not confirmed private (got '${visibility:-no answer}'): create it as a private package and grant this repository Actions write access (see the environment bring-up checklist)"
  done
}

login() {
  local host
  host="$(registry)"
  [ -n "${GITHUB_TOKEN-}" ] || fail "GITHUB_TOKEN must hold the registry token"
  printf '%s' "$GITHUB_TOKEN" | docker login "${host%%/*}" --username "${GITHUB_ACTOR:?}" --password-stdin
}

check() {
  : "${GITHUB_SHA:?}" "${GITHUB_REF:?}" "${GITHUB_REPOSITORY:?}"
  require_ref
  packages
  require_in_main
  require_full_ci
  require_release_migrations
  if document_final; then
    echo "publish: $(registry)/liwan-release:$GITHUB_SHA is already published and final: not rebuilding, staging notification still requires admission"
    set_output state published
  else
    set_output state build
  fi
}

build() {
  local image reference local_name dockerfile context args target argv pair platform tag
  : "${GITHUB_SHA:?}" "${GITHUB_RUN_ID:?}" "${GITHUB_REF:?}" "${GITHUB_REPOSITORY:?}" "${GITHUB_SERVER_URL:?}"
  require_ref
  platform="$(build_platform)"
  use_builder
  while IFS=$'\t' read -r image reference local_name dockerfile context args target; do
    argv=()
    for pair in ${args//,/ }; do argv+=(--build-arg "$pair"); done
    [ -z "$target" ] || argv+=(--target "$target")
    tag="$(platform_tag "$image" "$platform")"
    docker buildx build --platform "$platform" -f "$dockerfile" ${argv[@]+"${argv[@]}"} --provenance=false \
      --label "org.opencontainers.image.source=$GITHUB_SERVER_URL/$GITHUB_REPOSITORY" \
      --label "org.opencontainers.image.revision=$GITHUB_SHA" --load -t "$tag" "$context"
    docker tag "$tag" "liwan-$local_name:ci-$GITHUB_RUN_ID"
  done < <(builds)
  LIWAN_IMAGE_PREBUILT=1 deploy/ci/image.sh
}

# Pushes the scanned images under the tag of this machine's platform. The tag must then hold the digest this run pushed: a
# tag moved in between cannot put another image into the release document.
push() {
  local image reference tag digest held platform
  : "${GITHUB_SHA:?}" "${GITHUB_RUN_ID:?}" "${GITHUB_REF:?}"
  require_ref
  platform="$(build_platform)"
  packages
  if document_final; then
    echo "publish: the release document of $GITHUB_SHA is already published and final: nothing is pushed"
    return 0
  fi
  while IFS=$'\t' read -r image reference _ _ _ _ _; do
    tag="$(platform_tag "$image" "$platform")"
    docker image inspect "$tag" > /dev/null 2>&1 || fail "no scanned image for $reference: run build first"
    docker push --quiet "$tag" > /dev/null
    digest="$(manifest_digest "$tag")"
    held="$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$tag")"
    grep -qFx "$image@$digest" <<< "$held" || fail "$tag holds $digest, not the image this run pushed"
  done < <(builds)
}

# Writes the release document of the commit, safely whatever the plan said: the registry is read again here, and once
# more after the write. A final document is left alone. Otherwise the expected map is computed here (every published image
# on every platform) and checked against the registry before anything is written: a tag that was not pushed, two equal
# digests of one image, or a digest whose os/architecture is not the platform it would be recorded under stops the run, so a
# document never covers fewer platforms than $PLATFORMS and never names an image of another architecture.
release() {
  local work anchor metadata image reference platform digest tag seen actual
  : "${GITHUB_SHA:?}" "${GITHUB_RUN_ID:?}" "${GITHUB_REF:?}"
  require_ref
  packages
  anchor="$(registry)/liwan-release"
  if document_final; then
    echo "publish: $anchor:$GITHUB_SHA is already published and final: nothing to write"
    return 0
  fi
  work="$(mktemp -d)"
  use_builder
  : > "$work/digests.tsv"
  while IFS=$'\t' read -r image reference _ _ _ _ _; do
    seen=" "
    for platform in "${PLATFORMS[@]}"; do
      tag="$(platform_tag "$image" "$platform")"
      digest="$(manifest_digest "$tag")" || fail "$tag is not in the registry: the $platform build did not push it, so no release document is written"
      case "$seen" in *" $digest "*) fail "$tag holds $digest, the digest of another platform of $image: no release document is written" ;; esac
      seen="$seen$digest "
      printf '%s\t%s\t%s\t%s\n' "$reference" "$image" "$platform" "$digest" >> "$work/digests.tsv"
    done
  done < <(builds)
  while IFS=$'\t' read -r reference image platform digest; do
    actual="$(image_platform "$image@$digest")" || fail "cannot read the platform of $image@$digest: no release document is written"
    [ "$actual" = "$platform" ] || fail "$image@$digest is $actual, not $platform: no release document is written"
  done < "$work/digests.tsv"
  python3 -c '
import json, sys
images, platforms = {}, {}
for line in open(sys.argv[1]):
    reference, image, platform, digest = line.rstrip("\n").split("\t")
    platforms.setdefault(reference, {})[platform] = digest
    if platform == sys.argv[4]:
        images[reference] = f"{image}@{digest}"
json.dump(images, open(sys.argv[2], "w"))
json.dump(platforms, open(sys.argv[3], "w"))
' "$work/digests.tsv" "$work/images.json" "$work/platforms.json" "$PRIMARY_PLATFORM"
  PYTHONPATH=. python3 -B deploy/ci/lib/release_manifest.py --commit "$GITHUB_SHA" --run-id "$GITHUB_RUN_ID" \
    --images "$work/images.json" --platforms "$work/platforms.json" > "$work/release.json"
  printf 'FROM scratch\nCOPY release.json /release.json\n' > "$work/Dockerfile"
  metadata="$work/metadata.json"
  docker buildx build --platform "$PRIMARY_PLATFORM" --provenance=false --push -t "$anchor:$GITHUB_SHA" \
    --label "org.opencontainers.image.source=${GITHUB_SERVER_URL:?}/${GITHUB_REPOSITORY:?}" --metadata-file "$metadata" "$work"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    { printf 'Release document for %s\n\n| Image | Platform | Digest |\n| --- | --- | --- |\n' "$GITHUB_SHA"
      awk -F'\t' '{ printf "| %s | %s | %s |\n", $1, $3, $4 }' "$work/digests.tsv"
      printf '\nRelease document: `%s@%s`\n' "$anchor" "$(metadata_digest "$metadata")"
    } >> "$GITHUB_STEP_SUMMARY"
  fi
  verify_written "$anchor:$GITHUB_SHA" "$work/digests.tsv"
  rm -rf "$work"
}

# This read-only step runs after both fresh publication and the already-final path. Hook secrets are absent.
# Its temporary document and remote listing are private to this process and removed on any outcome.
check_staging() (
  local work anchor inspection checkout_status
  : "${GITHUB_SHA:?}" "${GITHUB_REF:?}"
  require_ref
  require_in_main
  checkout_status="$(git --no-optional-locks status --porcelain --untracked-files=normal --ignore-submodules=none)" \
    || fail "staging admission refused: checkout status could not be verified"
  [ "$(git rev-parse HEAD)" = "$GITHUB_SHA" ] && [ -z "$checkout_status" ] \
    || fail "staging admission refused: checkout must be the clean release commit"
  (packages) 2>/dev/null || fail "staging admission registry read failed: package privacy could not be confirmed"
  work="$(mktemp -d)"
  trap 'rm -rf "$work"' EXIT
  anchor="$(registry)/liwan-release:$GITHUB_SHA"
  if ! inspection="$(docker buildx imagetools inspect "$anchor" --format '{{json .Manifest}}' 2>&1)"; then
    if grep -qiE 'not found|manifest unknown' <<< "$inspection"; then
      fail "staging admission refused: release document is missing"
    fi
    fail "staging admission registry read failed: release document existence is unconfirmed"
  fi
  fetch_document "$anchor" > "$work/document.json" 2>/dev/null \
    || fail "staging admission registry read failed: cannot read the published release document"
  git ls-remote origin 'refs/tags/release/*' > "$work/tags" 2>/dev/null \
    || fail "staging admission registry/source read failed: cannot confirm the current highest tag"
  PYTHONPATH=. python3 -B deploy/ci/lib/release_manifest.py --staging-check --read "$work/document.json" \
    --commit "$GITHUB_SHA" --tags "$work/tags" --ref "$GITHUB_REF" \
    || fail "staging admission refused: notification held; do not start the staging job manually"
  echo "publish: staging admission passed for the published release document and current highest tag"
)

case "${1:-}" in
  verify-ci) shift; verify_ci "$@" ;;
  check-staging) check_staging ;;
  plan|packages|login|check|build|push|release) "$@" ;;
  *) echo "usage: publish.sh plan | packages | login | verify-ci SHA | check | build | push | release | check-staging" >&2; exit 2 ;;
esac
