#!/usr/bin/env bash
set -euo pipefail

git config --local user.name 'github-actions[bot]'
git config --local user.email 'github-actions[bot]@users.noreply.github.com'
git fetch origin main

branch_ref=$(git ls-remote --heads origin refs/heads/automation/data)
if [ -n "$branch_ref" ]; then
  git fetch origin +refs/heads/automation/data:refs/remotes/origin/automation/data
  base=$(git merge-base origin/main refs/remotes/origin/automation/data)
  git diff --no-renames --name-only -z "$base" refs/remotes/origin/automation/data |
  while IFS= read -r -d '' path; do
    case "$path" in
      latest/*.csv|latest/*.json|app/data/hit_eda/*.csv|dev/decision_science/impact_of_hits/data/*.csv)
        entry=$(git ls-tree refs/remotes/origin/automation/data -- ":(literal)$path")
        if [ -n "$entry" ] && [ "${entry%% *}" != 100644 ]; then
          echo "Unsafe data branch file mode: $path" >&2
          exit 1
        fi
        ;;
      *)
        echo "Unexpected data branch change: $path" >&2
        exit 1
        ;;
    esac
  done
  git checkout -b automation/data refs/remotes/origin/automation/data
  git merge --no-edit origin/main
else
  git checkout -b automation/data origin/main
fi
