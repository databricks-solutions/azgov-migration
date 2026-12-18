#!/usr/bin/env bash
# Saves the runtime versions and the node types of the new workspace to lists/.
#
# The bundle runs this script on your computer, in the root of the bundle:
#
#   databricks bundle run lists -t new -p <profile>
set -euo pipefail

if [ "${1:-}" = "-h" ]; then
  echo "Usage: databricks bundle run lists -t new -p <profile>"
  exit 0
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)" # The root of the bundle.

if [ "${DATABRICKS_BUNDLE_TARGET:-}" != "new" ]; then
  echo "Save the lists with the target new: databricks bundle run lists -t new -p <profile>" >&2
  exit 2
fi
profile="${DATABRICKS_CONFIG_PROFILE:-}"
if [ -z "$profile" ]; then
  echo "Select the new workspace with a profile: -p <profile>" >&2
  exit 2
fi

# The CLI reads DATABRICKS_* variables, and they can conflict with the profile. Keep only the profile.
for v in $(env | sed -n 's/^\(DATABRICKS_[A-Z0-9_]*\)=.*/\1/p'); do unset "$v"; done
export DATABRICKS_CONFIG_PROFILE="$profile"

mkdir -p "$root/lists"
databricks clusters spark-versions --output json > "$root/lists/spark-versions-new.json"
databricks clusters list-node-types --output json > "$root/lists/node-types-new.json"
echo "Saved the runtime versions and the node types of the new workspace to $root/lists"
