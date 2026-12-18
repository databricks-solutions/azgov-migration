#!/usr/bin/env bash
# Exports a legacy workspace into export/<name>/, and saves the secret scope list of the workspace there.
#
# The bundle runs this script on your computer, in the root of the bundle:
#
#   databricks bundle run export -t legacy -p <profile> --var export_name=<name>
#
# The bundle sets EXPORT_NAME, EXPORTER_BINARY, and EXPORT_COMPUTE from its variables. If EXPORTER_BINARY is empty,
# the script uses the exporter that install-exporter.sh installs.
#
# The export for the migration leaves out all-purpose clusters. For the assessment, add --var export_compute=true, so
# that the report also covers all-purpose clusters. Do not apply that export.
set -euo pipefail

if [ "${1:-}" = "-h" ]; then
  echo "Usage: databricks bundle run export -t legacy -p <profile> --var export_name=<name> [--var exporter_binary=<path>]"
  echo "       [--var export_compute=true]"
  exit 0
fi

version=1.143.0 # The tested provider version. See docs/03-migrate-workspace-assets/01-setup.md.
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)" # The root of the bundle.

if [ "${DATABRICKS_BUNDLE_TARGET:-}" != "legacy" ]; then
  echo "Run the export with the target legacy: databricks bundle run export -t legacy -p <profile>" >&2
  exit 2
fi
if [ -z "${EXPORT_NAME:-}" ]; then
  echo "Set the folder name for this legacy workspace: --var export_name=<name>" >&2
  exit 2
fi
profile="${DATABRICKS_CONFIG_PROFILE:-}"
if [ -z "$profile" ]; then
  echo "Select the legacy workspace with a profile: -p <profile>" >&2
  exit 2
fi

# The exporter reads DATABRICKS_* variables, and they can conflict with the profile. Keep only the profile.
for v in $(env | sed -n 's/^\(DATABRICKS_[A-Z0-9_]*\)=.*/\1/p'); do unset "$v"; done
export DATABRICKS_CONFIG_PROFILE="$profile"

bin="${EXPORTER_BINARY:-}"
if [ -z "$bin" ]; then
  bin=$(ls "$HOME"/.databricks-exporter/"$version"/*/terraform-provider-databricks_v"$version" 2>/dev/null |
    head -n 1 || true)
fi
if [ -z "$bin" ] || [ ! -x "$bin" ]; then
  echo "Exporter not found. Run install-exporter.sh, or set --var exporter_binary=<path>." >&2
  exit 2
fi

skip="-settings,-wsconf,-compute"
if [ "${EXPORT_COMPUTE:-false}" = "true" ]; then
  skip="-settings,-wsconf"
fi
dir="$root/export/$EXPORT_NAME"
echo "Exporting the legacy workspace of profile $profile to $dir"
# -excludeRegex leaves out the job and the files of this bundle, if the bundle is deployed in the workspace.
"$bin" exporter -skip-interactive -listing="all,$skip" -services="all,$skip" -excludeRegex=azgov-migration \
  -directory="$dir"
databricks secrets list-scopes --output json > "$dir/legacy-secret-scopes.json"
echo "Done. Next: run assess.py on $dir"
