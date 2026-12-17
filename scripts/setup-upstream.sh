#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
checkout="$root/work/upstream"
read -r revision _ < "$root/scripts/skill.lock"
mkdir -p "$root/work"
if [[ ! -d "$checkout/.git" ]]; then
  git clone --no-checkout --filter=blob:none https://github.com/cloudflare/security-audit-skill.git "$checkout"
  git -C "$checkout" checkout --detach "$revision"
fi
if [[ "$(git -C "$checkout" rev-parse HEAD)" != "$revision" ]] ||
   [[ -n "$(git -C "$checkout" status --porcelain --untracked-files=no)" ]]; then
  echo "Expected a clean Cloudflare security-audit-skill checkout at $revision" >&2
  exit 1
fi
