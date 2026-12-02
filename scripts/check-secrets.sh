#!/usr/bin/env bash
# Scan tracked files without local caches or ignored configuration.

set -euo pipefail

root_dir="$(cd "$(dirname "$0")/.." && pwd)"
scan_dir="$(mktemp -d)"
trap 'rm -rf "$scan_dir"' EXIT

git ls-files -z | while IFS= read -r -d '' path; do
  if [[ -f "$path" && ! -L "$path" ]]; then
    mkdir -p "$scan_dir/$(dirname -- "$path")"
    cp -- "$path" "$scan_dir/$path"
  fi
done

"$root_dir/build/tools/gitleaks" dir --redact --no-banner "$scan_dir"
