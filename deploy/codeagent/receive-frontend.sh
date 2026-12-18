#!/usr/bin/env bash
# The web service reads /app/frontend/dist from a read-only bind mount.
set -euo pipefail
umask 077
export LC_ALL=C
base=$1
name=$2
sha=$3
fail() { echo "$*" >&2; exit 1; }

[[ $base == /* && $name =~ ^[a-z][a-z0-9-]{1,38}$ && $sha =~ ^[a-f0-9]{64}$ ]] || exit 2
cd -- "$base"
base=$(pwd -P)
live=$base/sec-agent-codeagent
dist=./app/frontend/dist
web=$name-web
[[ $base != / && -f $live/run.sh && ! -L $live ]] || fail "Check remote_dir. No installed service found."
exec 9>.deploy.lock
flock -n 9 || fail "Another deployment is in progress."
cd -- "$live"
for dir in app app/frontend "$dist" "$dist/assets"; do
  [[ -d $dir && ! -L $dir ]] || fail "Invalid frontend directory: $dir"
done
for file in SHA256SUMS "$dist/index.html"; do
  [[ -f $file && ! -L $file ]] || fail "Invalid installation file: $file"
done
actual=$(docker inspect --type container -f '{{.State.Running}}|{{index .Config.Labels "secagent.ca.instance"}}|{{range .Mounts}}{{if eq .Destination "/app"}}{{.Type}}|{{.Source}}{{end}}{{end}}' "$web")
[[ $actual == "true|$name|bind|$live/app" ]] || fail "Check the running web container, instance and remote_dir."

tmp=$(mktemp -d "$live/.frontend.XXXXXXXX")
changed=0
added=()
cleanup() {
  local code=$?
  trap - EXIT HUP INT TERM
  if (( changed )); then
    echo "Frontend update failed. Restoring previous files." >&2
    mv -fT -- "$tmp/old-index" "$dist/index.html"
    mv -fT -- "$tmp/old-sums" SHA256SUMS
    for file in "${added[@]}"; do rm -f -- "$file"; done
  fi
  rm -rf -- "$tmp"
  exit "$code"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
cat > "$tmp/web.tar.gz"
printf '%s  %s\n' "$sha" "$tmp/web.tar.gz" | sha256sum --check --quiet
# Only regular files from the two Vite output locations may be installed.
tar -tvzf "$tmp/web.tar.gz" | awk '$1 !~ /^-/ {exit 1}' || fail "Unexpected archive member type."
tar -tzf "$tmp/web.tar.gz" | awk '
  $0 != "index.html" && $0 !~ /^assets\/[A-Za-z0-9_-][A-Za-z0-9._-]*$/ {exit 1}
  seen[$0]++ {exit 1}
' || fail "Unexpected frontend file name."
mkdir "$tmp/new"
tar -xzf "$tmp/web.tar.gz" --no-same-owner -C "$tmp/new"
(
  cd "$tmp/new"
  [[ -s index.html && -d assets ]] || fail "Incomplete frontend bundle."
  chmod 644 index.html assets/*
  sha256sum index.html assets/* | sed 's|  |  ./app/frontend/dist/|' > "$tmp/new-sums"
)

# Preserve the checksums of all unrelated files and cached assets from prior builds.
awk 'NR==FNR {new[$2]=1; next} !($2 in new)' "$tmp/new-sums" SHA256SUMS > "$tmp/manifest"
cat "$tmp/new-sums" >> "$tmp/manifest"
chmod --reference=SHA256SUMS "$tmp/manifest"
cp -p -- SHA256SUMS "$tmp/old-sums"
cp -p -- "$dist/index.html" "$tmp/old-index"
changed=1
for src in "$tmp"/new/assets/*; do
  dest="$dist/assets/${src##*/}"
  if [[ -e $dest || -L $dest ]]; then
    [[ -f $dest && ! -L $dest ]] && cmp -s -- "$src" "$dest" || fail "Conflicting asset: $dest"
  else
    added+=("$dest")
    mv -T -- "$src" "$dest"
  fi
done
# Publish the entry point last. Already open tabs can still load the old assets.
mv -fT -- "$tmp/manifest" SHA256SUMS
mv -fT -- "$tmp/new/index.html" "$dist/index.html"
docker exec -i "$web" python -c '
import hashlib, http.client, sys
for line in sys.stdin:
    expected, name = line.strip().split("  ", 1)
    path = name.removeprefix("./app/frontend/dist")
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=10)
    conn.request("GET", "/" if path == "/index.html" else path)
    response = conn.getresponse()
    if response.status != 200 or hashlib.sha256(response.read()).hexdigest() != expected:
        raise SystemExit("Web verification failed: " + path)
    conn.close()
' < "$tmp/new-sums"
changed=0
echo "Frontend verified: $web"
