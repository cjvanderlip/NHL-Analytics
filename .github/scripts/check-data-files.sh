#!/usr/bin/env bash
# Fail unless everything changed between two commits is a regular CSV/JSON file in the collectors' data folders.
# Usage: check-data-files.sh <base> <head>
set -euo pipefail

base=$1
head=$2
git diff --no-renames --name-only -z "$base" "$head" |
while IFS= read -r -d '' path; do
  case "$path" in
    latest/*.csv|latest/*.json|app/data/hit_eda/*.csv|dev/decision_science/impact_of_hits/data/*.csv)
      entry=$(git ls-tree "$head" -- ":(literal)$path")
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
