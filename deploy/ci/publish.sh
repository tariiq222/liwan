#!/usr/bin/env bash
# Publish stage: build the production images natively for linux/arm64 and linux/amd64, scan them, and only then write
# them to the private GitHub container registry (ghcr.io) with the release document of the commit. Run by
# .github/workflows/publish.yml for a release/19.0.X.Y.Z tag only; the owned images and how they are built come from
# deploy/production-images.json. Each platform is built by its own leg on a runner of that architecture (nothing is
# emulated); a leg takes its platform from the machine it runs on. The document, under liwan-release:<commit>, covers both
# platforms and is written only when both legs pushed. An existing valid document is final (see `check`).
#   plan           print the images and the registry; touches nothing (local inspection)
#   packages       refuse unless every package this run pushes to (the images and liwan-release) already exists in
#                  the registry and is private; the workflow never creates one (check, push and merge run it first)
#   login          sign in to the registry host with GITHUB_TOKEN (read from the environment, passed on stdin)
#   check          decide what this run does and write it as `state=` to $GITHUB_OUTPUT: `published` (the document of
#                  the commit is final, see below: nothing is rebuilt, so the digests a host may have pulled stay
#                  valid and the caller only tells the environment again) or `build`. The ref must be a release tag
#                  whose commit is in origin/main, and the full ci run of that commit on main must be green
#   build          build every image for the platform of this machine (uname -m: aarch64 or arm64 is linux/arm64,
#                  x86_64 is linux/amd64, any other machine is refused) into the local daemon (nothing reaches the
#                  registry), then smoke-check and scan them with deploy/ci/image.sh (the same images, tagged locally)
#   push           only after build passed: push each image under <commit>-<arch> for the platform of this machine and
#                  check the tag holds exactly what was pushed
#   merge          read the <commit>-<arch> tag of every platform (a missing one stops the run before anything is
#                  written), join them into an index under the full commit SHA, write the release document
#                  (deploy/ci/lib/release_manifest.py) and push it as <registry>/liwan-release:<commit>, a scratch
#                  image for both platforms holding exactly one file, /release.json, so a plain `docker pull` works on
#                  either host. `images` of the document names the linux/arm64 digest of each image; `platforms` lists
#                  the digest of each image for both platforms.
# A document is final once a host could use it: valid for the commit and recording linux/arm64, the platform every
# published document and carrier image has, including those written before amd64 was added. A final document, whether it
# covers arm64 alone (written before x86 images existed) or both platforms, is never rebuilt or rewritten. A host requires
# only its own platform (deploy/release/source.py). A document that is readable but not valid for the commit, or does not
# record arm64 (never written by this script), is not final and is replaced. A carrier that cannot be read from the
# registry, including one without a linux/arm64 image (fetch_document asks for that platform), stops the run, because the
# document might be final.
# Because the architecture tags are written only after the scan, a failed scan leaves no unscanned image in the registry.
# Docker comes from the environment; nothing here names a socket. The job token is read from the environment and never
# placed in an argument.
set -euo pipefail
export LC_ALL=C  # [0-9] below means the ASCII digits only
cd "$(dirname "$0")/.."/..
# The platforms every release publishes, one native build leg each. The first is the one `images` of the release document
# names; every published document and carrier image has it, including those written before amd64 was added.
PLATFORMS=(linux/arm64 linux/amd64)
PRIMARY_PLATFORM="${PLATFORMS[0]}"
# The platforms of the release document image, as one --platform value.
DOCUMENT_PLATFORMS="$(IFS=,; printf '%s' "${PLATFORMS[*]}")"

# One tab-separated line per published image: registry image, reference, local name for image.sh,
# Dockerfile, context, NAME=value build arguments (see deploy/image_pins.py --print-builds). CI-only builds are left out.
builds() { python3 -B deploy/image_pins.py --print-builds | awk -F'\t' '$1 != "-"'; }
registry() { builds | head -n 1 | cut -d/ -f1,2; }
fail() { echo "publish: $*" >&2; exit 1; }
set_output() { [ -z "${GITHUB_OUTPUT:-}" ] || printf '%s=%s\n' "$1" "$2" >> "$GITHUB_OUTPUT"; }
require_ref() {
  # The same tag form as deploy/release/source.py: three numbers, ASCII digits, no leading zero.
  [[ "$GITHUB_REF" =~ ^refs/tags/release/19\.0\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] \
    || fail "images are published from release/19.0.X.Y.Z tags only, not $GITHUB_REF"
}
# The platform this machine builds, from its own architecture, never from an input.
build_platform() {
  local arch machine
  machine="$(uname -m)"
  case "$machine" in
    aarch64|arm64) arch=arm64 ;;
    x86_64) arch=amd64 ;;
    *) fail "cannot build on a $machine machine: linux/arm64 (aarch64) and linux/amd64 (x86_64) are the only platforms built" ;;
  esac
  printf '%s\n' "${PLATFORMS[@]}" | grep -qxF "linux/$arch" || fail "linux/$arch is not a published platform (${PLATFORMS[*]})"
  printf 'linux/%s' "$arch"
}
# The per-platform tag of an image: arch_tag <image> <platform>.
arch_tag() { printf '%s:%s-%s' "$1" "$GITHUB_SHA" "${2#linux/}"; }
require_in_main() {
  git rev-parse --verify --quiet origin/main > /dev/null || fail "origin/main is not fetched: check out with the full history"
  git merge-base --is-ancestor "$GITHUB_SHA" origin/main || fail "$GITHUB_REF names $GITHUB_SHA, which is not in main"
}
# The tag publishes the images of one commit, and nothing is proved about that commit if its own full ci run on main
# is not green: every one of the thirteen stage groups, every matrix job and ci-result. The newest completed push run
# of $GITHUB_SHA is read from the GitHub API with the job token, then its jobs; a run that failed, was cancelled or
# never completed refuses, and so does a stage job that was skipped, because a skipped job is not a green one. The
# refusal names the run and the stage (deploy/ci/lib/ci_gate.py decides).
require_full_ci() {
  local runs run jobs answer
  runs="$(api "https://api.github.com/repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/runs?head_sha=$GITHUB_SHA&event=push&branch=main&status=completed&per_page=100")" \
    || fail "cannot read the ci runs of $GITHUB_SHA from the GitHub API"
  run="$(python3 -B deploy/ci/lib/ci_gate.py select --sha "$GITHUB_SHA" --runs <(printf '%s' "$runs"))" || fail "$run"
  jobs="$(api "https://api.github.com/repos/$GITHUB_REPOSITORY/actions/runs/$run/jobs?per_page=100")" \
    || fail "cannot read the jobs of ci run $run from the GitHub API"
  answer="$(python3 -B deploy/ci/lib/ci_gate.py verify --sha "$GITHUB_SHA" --runs <(printf '%s' "$runs") \
    --jobs <(printf '%s' "$jobs"))" || fail "$answer"
  echo "publish: $answer"
}
manifest_digest() { docker buildx imagetools inspect "$1" --format '{{json .Manifest}}' | python3 -c 'import json, sys; print(json.load(sys.stdin)["digest"])'; }
metadata_digest() { python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["containerimage.digest"])' "$1"; }
# /release.json of a release document image, on stdout: a scratch image has no command, so it is created, not run, for
# $PRIMARY_PLATFORM because every carrier image has it (the ones written before x86 images existed have only it) and the
# runner may be amd64. The registry's current content is always read (--pull always): an image already in the local store
# is not refreshed by a `buildx --push`, and a stale copy would hide the document this run just wrote or another run
# replaced. Every step is checked, because callers run it where errexit is off.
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
  builds | while IFS=$'\t' read -r image reference _ dockerfile context args; do
    echo "image: $image (docker build -f $dockerfile $context; args: ${args:-none})"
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
# After writing the document: the registry must hold the digests this run wrote. The workflow serializes the runs of one
# commit, so this guards against anything else replacing the document between the write and now; a run that finds another
# document fails here, and its re-run repairs it.
verify_written() {
  local work
  work="$(mktemp -d)"
  fetch_document "$1" > "$work/document.json"
  read_platforms "$work/document.json" > "$work/platforms.json"
  python3 -c '
import json, sys
recorded = json.load(open(sys.argv[2]))
for line in open(sys.argv[1]):
    reference, _, platform, digest = line.rstrip("\n").split("\t")
    if recorded.get(reference, {}).get(platform) != digest:
        sys.exit(1)' "$2" "$work/platforms.json" || fail "$1 does not hold the digests this run wrote: another run replaced the document; re-run this job"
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
  if document_final; then
    echo "publish: $(registry)/liwan-release:$GITHUB_SHA is already published and final: not rebuilding, staging is told again"
    set_output state published
  else
    set_output state build
  fi
}

build() {
  local image reference local_name dockerfile context args argv pair platform
  : "${GITHUB_SHA:?}" "${GITHUB_RUN_ID:?}" "${GITHUB_REF:?}" "${GITHUB_REPOSITORY:?}" "${GITHUB_SERVER_URL:?}"
  require_ref
  platform="$(build_platform)"
  use_builder
  while IFS=$'\t' read -r image reference local_name dockerfile context args; do
    argv=()
    for pair in ${args//,/ }; do argv+=(--build-arg "$pair"); done
    docker buildx build --platform "$platform" -f "$dockerfile" ${argv[@]+"${argv[@]}"} --provenance=false \
      --label "org.opencontainers.image.source=$GITHUB_SERVER_URL/$GITHUB_REPOSITORY" \
      --label "org.opencontainers.image.revision=$GITHUB_SHA" --load -t "$(arch_tag "$image" "$platform")" "$context"
    docker tag "$(arch_tag "$image" "$platform")" "liwan-$local_name:ci-$GITHUB_RUN_ID"
  done < <(builds)
  LIWAN_IMAGE_PREBUILT=1 deploy/ci/image.sh
}

# Pushes the scanned images of this machine's platform. The tag must then hold the digest this run pushed: a tag
# moved in between cannot put another image into the release document.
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
  while IFS=$'\t' read -r image reference _ _ _ _; do
    tag="$(arch_tag "$image" "$platform")"
    docker image inspect "$tag" > /dev/null 2>&1 || fail "no scanned image for $reference: run build first"
    docker push --quiet "$tag" > /dev/null
    digest="$(manifest_digest "$tag")"
    held="$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$tag")"
    grep -qFx "$image@$digest" <<< "$held" || fail "$tag holds $digest, not the image this run pushed"
  done < <(builds)
}

# The digest the file $1 (reference, image, platform, digest per line) records for a reference and a platform.
recorded_digest() { awk -F'\t' -v reference="$2" -v platform="$3" '$1 == reference && $3 == platform { print $4 }' "$1"; }

# Joins the per-platform images under the commit tag and writes the release document of the commit, safely whatever the
# plan said: the registry is read again here, and once more after the write. A final document is left alone. Otherwise
# the <commit>-<arch> tag of every platform is read first: a platform whose leg did not push stops the run before the
# commit tag or the document is written, so a document never covers fewer platforms than $PLATFORMS.
merge() {
  local work anchor metadata image reference platform digest tag argv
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
  while IFS=$'\t' read -r image reference _ _ _ _; do
    for platform in "${PLATFORMS[@]}"; do
      tag="$(arch_tag "$image" "$platform")"
      digest="$(manifest_digest "$tag")" || fail "$tag is not in the registry: the $platform build did not push, so no release document is written"
      printf '%s\t%s\t%s\t%s\n' "$reference" "$image" "$platform" "$digest" >> "$work/digests.tsv"
    done
  done < <(builds)
  while IFS=$'\t' read -r image reference _ _ _ _; do
    argv=()
    for platform in "${PLATFORMS[@]}"; do argv+=("$image@$(recorded_digest "$work/digests.tsv" "$reference" "$platform")"); done
    docker buildx imagetools create -t "$image:$GITHUB_SHA" "${argv[@]}"
  done < <(builds)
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
  docker buildx build --platform "$DOCUMENT_PLATFORMS" --provenance=false --push -t "$anchor:$GITHUB_SHA" \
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

case "${1:-}" in
  plan|packages|login|check|build|push|merge) "$@" ;;
  *) echo "usage: publish.sh plan | packages | login | check | build | push | merge" >&2; exit 2 ;;
esac
