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
mkdir -p "$root/lists"
databricks clusters spark-versions --output json > "$root/lists/spark-versions-new.json"
databricks clusters list-node-types --output json > "$root/lists/node-types-new.json"
echo "Saved the runtime versions and the node types of the new workspace to $root/lists"
