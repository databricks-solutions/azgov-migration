#!/usr/bin/env bash
# Downloads a pinned version of the Databricks Terraform provider (which includes the exporter),
# verifies its checksum, and prints an alias for running the exporter.
#
# Usage: ./install-exporter.sh [-v version] [-a architecture] [-d install_dir]
set -euo pipefail

version="1.143.0"
architecture=""
install_root="${HOME}/.databricks-exporter"

usage() {
  cat <<EOF
Usage: $0 [-v version] [-a architecture] [-d install_dir]
  -v  Provider version (default: ${version})
  -a  Architecture: darwin_arm64, darwin_amd64, linux_amd64, or linux_arm64 (default: detected)
  -d  Install directory (default: ${install_root})
EOF
  exit 1
}

while getopts ":v:a:d:h" opt; do
  case "$opt" in
    v) version="$OPTARG" ;;
    a) architecture="$OPTARG" ;;
    d) install_root="$OPTARG" ;;
    h) usage ;;
    :) echo "Option -$OPTARG requires an argument." >&2; usage ;;
    \?) echo "Invalid option: -$OPTARG" >&2; usage ;;
  esac
done

# Detect the architecture if one wasn't given
if [[ -z "$architecture" ]]; then
  case "$(uname -s)" in
    Darwin) os="darwin" ;;
    Linux) os="linux" ;;
    *) echo "Unsupported OS: $(uname -s). Use -a to set the architecture." >&2; exit 1 ;;
  esac
  case "$(uname -m)" in
    arm64 | aarch64) cpu="arm64" ;;
    x86_64 | amd64) cpu="amd64" ;;
    *) echo "Unsupported CPU: $(uname -m). Use -a to set the architecture." >&2; exit 1 ;;
  esac
  architecture="${os}_${cpu}"
fi

release_url="https://github.com/databricks/terraform-provider-databricks/releases/download/v${version}"
zip_name="terraform-provider-databricks_${version}_${architecture}.zip"
sums_name="terraform-provider-databricks_${version}_SHA256SUMS"
install_dir="${install_root}/${version}/${architecture}"
binary="${install_dir}/terraform-provider-databricks_v${version}"

download_dir="$(mktemp -d)"
trap 'rm -rf "$download_dir"' EXIT

echo "Downloading ${zip_name}..."
curl -fsSL -o "${download_dir}/${zip_name}" "${release_url}/${zip_name}"
curl -fsSL -o "${download_dir}/${sums_name}" "${release_url}/${sums_name}"

echo "Verifying checksum..."
expected="$(awk -v name="$zip_name" '$2 == name { print $1 }' "${download_dir}/${sums_name}")"
if [[ -z "$expected" ]]; then
  echo "No checksum found for ${zip_name}." >&2
  exit 1
fi
if command -v sha256sum >/dev/null 2>&1; then
  actual="$(sha256sum "${download_dir}/${zip_name}" | awk '{ print $1 }')"
else
  actual="$(shasum -a 256 "${download_dir}/${zip_name}" | awk '{ print $1 }')"
fi
if [[ "$expected" != "$actual" ]]; then
  echo "Checksum mismatch for ${zip_name}: expected ${expected}, got ${actual}." >&2
  exit 1
fi

mkdir -p "$install_dir"
unzip -oq "${download_dir}/${zip_name}" -d "$install_dir"
chmod +x "$binary"

echo
echo "Installed the exporter to ${binary}"
echo "Run this command (or add it to your shell profile) to create the exporter alias:"
echo
echo "  alias exporter='${binary} exporter'"
