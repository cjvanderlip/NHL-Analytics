#!/usr/bin/env bash
# Merge the automated data PR at the exact commit that passed "Data checks" (see merge_data_pr.yml).
# Exits 0 without merging if that commit is no longer the PR head: the newer commit gets its own run.
set -euo pipefail

: "${GH_TOKEN:?GitHub token is required}"
: "${GITHUB_REPOSITORY:?GitHub repository is required}"
: "${CHECKED_SHA:?Checked commit is required}"
attempts=${MERGE_ATTEMPTS:-40}
delay=${MERGE_DELAY:-15}

pr=$(gh pr list --repo "$GITHUB_REPOSITORY" --head automation/data --base main --state open \
  --json number,headRefOid,isCrossRepository \
  --jq "[.[] | select(.isCrossRepository == false and .headRefOid == \"$CHECKED_SHA\")][0].number // empty")
if [ -z "$pr" ]; then
  echo "No open data pull request at $CHECKED_SHA; nothing to merge"
  exit 0
fi

git fetch origin main +refs/heads/automation/data:refs/remotes/origin/automation/data
if [ "$(git rev-parse refs/remotes/origin/automation/data)" != "$CHECKED_SHA" ]; then
  echo "Data branch moved past $CHECKED_SHA; leaving it to the next run"
  exit 0
fi

base=$(git merge-base origin/main "$CHECKED_SHA")
bash "$(dirname "$0")/check-data-files.sh" "$base" "$CHECKED_SHA"
# The collectors only add or update files, so a deletion needs a person to look at it.
deleted=$(git diff --no-renames --diff-filter=D --name-only "$base" "$CHECKED_SHA")
if [ -n "$deleted" ]; then
  echo "::error::Data pull request #$pr deletes files; review it by hand: $deleted"
  exit 1
fi

# CodeQL can finish after Data checks; wait until GitHub reports the PR as mergeable under main's rules.
for ((i = 1; i <= attempts; i++)); do
  view=$(gh pr view "$pr" --repo "$GITHUB_REPOSITORY" --json headRefOid,mergeStateStatus \
    --jq '"\(.headRefOid) \(.mergeStateStatus)"')
  read -r sha state <<< "$view"
  if [ "$sha" != "$CHECKED_SHA" ]; then
    echo "Data pull request #$pr moved past $CHECKED_SHA; leaving it to the next run"
    exit 0
  fi
  case "$state" in
    CLEAN)
      gh pr merge "$pr" --repo "$GITHUB_REPOSITORY" --merge --match-head-commit "$CHECKED_SHA"
      echo "Merged data pull request #$pr"
      exit 0
      ;;
    DIRTY)
      echo "::error::Data pull request #$pr conflicts with main; resolve it by hand"
      exit 1
      ;;
  esac
  echo "Waiting for pull request #$pr ($state), $i/$attempts"
  sleep "$delay"
done
echo "::error::Data pull request #$pr did not become mergeable; review it by hand"
exit 1
