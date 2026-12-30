#!/usr/bin/env bash
set -euo pipefail

git config --local user.name 'github-actions[bot]'
git config --local user.email 'github-actions[bot]@users.noreply.github.com'
git fetch origin main

git checkout -B automation/data origin/main

branch_ref=$(git ls-remote --heads origin refs/heads/automation/data)
if [ -n "$branch_ref" ]; then
  git fetch origin +refs/heads/automation/data:refs/remotes/origin/automation/data
  # Carry over the unmerged data on the branch. Once the branch is merged (an ancestor of main), main's
  # latest/ already has it, plus any fix made on main since, which the branch copy would overwrite.
  if git merge-base --is-ancestor refs/remotes/origin/automation/data origin/main; then
    echo "automation/data is already merged into main; starting from main's data"
  else
    git checkout refs/remotes/origin/automation/data -- latest/
  fi
fi
