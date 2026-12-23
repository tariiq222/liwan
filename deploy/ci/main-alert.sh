#!/usr/bin/env bash
# CI alert: keep one open issue while a run on main is red.
#   ALERT_RESULT=<needs.<job>.result> deploy/ci/main-alert.sh ci|image-scan
# ci: the push-to-main run of the `ci` workflow (label ci-red). image-scan: the daily `image-scan` workflow
# (label image-scan-red).
# A failure opens the issue or, when one is open, comments the run URL with the failed jobs (ci) or the
# vulnerability lines in SCAN_FINDINGS (image-scan). A success comments the green run URL on the open issue and
# closes it. Any other result changes nothing.
# A `ci` run of a commit that is no longer the head of main changes nothing: pushes to main overlap, and an
# older green run must not close the alert of a newer red one. `image-scan` has no such check: main moves during
# the scan. Its concurrency group orders the runs, not their commits; the workflow checks out the branch tip, which
# is what makes every result describe the current main.
# A failing `gh` call fails the job on purpose: a broken alert must be seen.
set -euo pipefail
KIND="${1:-}"
required='GH_TOKEN GITHUB_REPOSITORY GITHUB_RUN_ID ALERT_RESULT'
case "$KIND" in
  ci) LABEL=ci-red; TITLE='CI is red on main'; required="$required GITHUB_SHA" ;;
  image-scan) LABEL=image-scan-red; TITLE='Image scan is red on main' ;;
  *) echo "usage: main-alert.sh ci|image-scan" >&2; exit 2 ;;
esac
for name in $required; do
  [ -n "${!name:-}" ] || { echo "main-alert: $name is required" >&2; exit 2; }
done
export GH_REPO="$GITHUB_REPOSITORY"
# The finding lines an issue body carries at most: GitHub refuses a body over 65536 characters.
MAX_LINES=300
MAX_CHARS=50000
RUN_URL="${GITHUB_SERVER_URL:-https://github.com}/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID"
open_issue() { gh issue list --label "$LABEL" --state open --limit 1 --json number --jq '.[0].number // empty'; }
failed_jobs() {
  gh run view "$GITHUB_RUN_ID" --json jobs \
    --jq '[.jobs[] | select(.conclusion == "failure" and .name != "ci-result") | .name] | join(", ")'
}
main_head() { gh api "repos/$GITHUB_REPOSITORY/commits/main" --jq .sha; }
scan_findings() {
  local all shown left
  all="$(printf '%s' "${SCAN_FINDINGS:-}")"
  if [ -z "$all" ]; then
    echo 'No vulnerability line was recorded: read the run log (build or scanner failure).'
    return
  fi
  shown="$(awk -v lines="$MAX_LINES" -v chars="$MAX_CHARS" 'NR <= lines && (used += length($0) + 1) <= chars' <<< "$all")"
  left=$(($(awk 'END { print NR }' <<< "$all") - $(awk 'END { print NR }' <<< "$shown")))
  printf '```\n%s\n```\n' "$shown"
  printf '%s' 'The list covers only what was scanned before the run stopped: check the run log for a scanner, SBOM or time-limit error.'
  [ "$left" -eq 0 ] || printf '\nAt least %s more lines left out: read the run log.' "$left"
}
case "$KIND:$ALERT_RESULT" in
  ci:failure|ci:success)
    head="$(main_head)"
    if [ "$GITHUB_SHA" != "$head" ]; then
      echo "run of $GITHUB_SHA is stale: main is at $head; no alert change"
      exit 0
    fi
    ;;
esac
case "$ALERT_RESULT" in
  failure)
    if [ "$KIND" = ci ]; then
      details="Failed jobs: $(failed_jobs)"
    else
      details="$(scan_findings)"
    fi
    body="The \`$KIND\` run is red: $RUN_URL
$details"
    issue="$(open_issue)"
    if [ -n "$issue" ]; then
      gh issue comment "$issue" --body "$body"
    else
      gh label create "$LABEL" --force --color B60205 --description "$TITLE"
      gh issue create --title "$TITLE" --label "$LABEL" --body "$body"
    fi
    ;;
  success)
    issue="$(open_issue)"
    if [ -n "$issue" ]; then
      gh issue comment "$issue" --body "The \`$KIND\` run is green again: $RUN_URL"
      gh issue close "$issue"
    fi
    ;;
  *) echo "result is $ALERT_RESULT: no alert change" ;;
esac
