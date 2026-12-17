#!/usr/bin/env bash
# One SSH session. stdin contains only the local tar.gz.
set -euo pipefail
umask 077
base=$1
filename=$2
sha=$3
action=$4
export R0_IMAGE="$5" SEC_AGENT_INSTANCE="$6" SEC_AGENT_PORT="$7" SEC_AGENT_BIND="$8"
[[ $base == /* && $base != / && $filename =~ ^sec-agent-codeagent-[a-z0-9-]+\.tar\.gz$ ]]
[[ $sha =~ ^[a-f0-9]{64}$ && ( $action == upload || $action == deploy ) ]]
mkdir -p -- "$base"
cd -- "$base"
base=$(pwd -P)
[[ $base != / ]]
exec 9>.deploy.lock
flock -n 9 || { echo "Another deployment is in progress." >&2; exit 1; }
mkdir -p releases
tmp=$(mktemp -d "$base/.upload.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
cat > "$tmp/$filename"
printf '%s  %s\n' "$sha" "$tmp/$filename" | sha256sum --check
mv -f -- "$tmp/$filename" "releases/$filename"
echo "Uploaded: $base/releases/$filename"
if [[ $action == upload ]]; then exit 0; fi

name=$SEC_AGENT_INSTANCE
web=$name-web
volume=$name-data
live=$base/sec-agent-codeagent
export SEC_AGENT_SKILLS_DIR="$base/skills"
export SEC_AGENT_CODEAGENT="${9:-auto}" R0_CAC_DIR="${10:-$base/login/.cac}"
if [[ $SEC_AGENT_CODEAGENT == auto ]] && docker container inspect "$name-cli" >/dev/null 2>&1; then
  # An upgrade must not silently remove a working bridge if its login path was changed.
  export SEC_AGENT_CODEAGENT=on
fi
if [[ -L $live || ( -e $live && ( ! -f $live/run.sh || ! -d $live/app ) ) ]]; then
  echo "Refusing to replace an unrecognized directory: $live" >&2
  exit 1
fi
tar -xzpf "releases/$filename" --no-same-owner -C "$tmp"
next=$tmp/sec-agent-codeagent
bash "$next/run.sh" check

# Only replace containers that were created by this instance in this directory.
old=()
running=()
for service in "$web" "$name-cli"; do
  if docker container inspect "$service" >/dev/null 2>&1; then
    owner=$(docker inspect -f '{{index .Config.Labels "secagent.ca.instance"}}' "$service")
    if [[ $service == "$web" ]]; then
      source=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/app"}}{{.Source}}{{end}}{{end}}' "$service")
      expected=$live/app
    else
      source=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/bridge"}}{{.Source}}{{end}}{{end}}' "$service")
      expected=$live/cli
    fi
    if [[ $owner != "$name" || $source != "$expected" || ! -d $expected ]]; then
      echo "Container $service belongs to another deployment. Check remote_dir and instance." >&2
      exit 1
    fi
    old+=("$service")
    if [[ $(docker inspect -f '{{.State.Running}}' "$service") == true ]]; then
      running+=("$service")
      if [[ $service == "$web" ]]; then
        docker exec "$web" python -c '
import sqlite3
db = sqlite3.connect("file:/data/db/audits.sqlite3?mode=ro", uri=True)
if db.execute("SELECT 1 FROM jobs WHERE status IN (?,?,?) LIMIT 1", ("uploading","queued","running")).fetchone():
    raise SystemExit("Wait for active jobs before upgrading.")'
      fi
    fi
  fi
done
has_data=0
if docker volume inspect "$volume" >/dev/null 2>&1; then
  owner=$(docker volume inspect -f '{{index .Labels "secagent.ca.instance"}}' "$volume")
  [[ $owner == "$name" ]] || { echo "Unrelated data volume: $volume" >&2; exit 1; }
  has_data=1
fi

mkdir -p backups
backup=$(mktemp -d "$base/backups/$(date +%Y%m%d-%H%M%S).XXXXXXXX")
suffix=$(basename "$backup")
echo "Backup: $backup"
new_live=0
starting=0
restore() {
  local code=$?
  trap - EXIT HUP INT TERM
  set +e
  echo "Deployment failed. Restoring previous application and containers." >&2
  if (( starting )); then bash "$live/run.sh" stop; fi
  if (( new_live )); then mv -T -- "$live" "$backup/failed"; fi
  if [[ -d $backup/previous && ! -e $live ]]; then mv -T -- "$backup/previous" "$live"; fi
  for service in "${old[@]}"; do
    if docker container inspect "$service-$suffix" >/dev/null 2>&1; then
      docker rename "$service-$suffix" "$service"
    fi
  done
  for service in "${running[@]}"; do docker start "$service"; done
  for service in "${running[@]}"; do
    if [[ $service == "$web" ]]; then
      if docker exec "$web" python launcher.py status; then
        echo "Previous web service is ready." >&2
      else
        echo "Previous service failed its health check. Check docker logs $web." >&2
      fi
    fi
  done
  echo "Database volume left in place. Check $backup before any manual database restore." >&2
  rm -rf -- "$tmp"
  exit "$code"
}
trap restore EXIT
trap 'exit 1' HUP INT TERM
for service in "${running[@]}"; do docker stop -t 45 "$service"; done
for service in "${old[@]}"; do docker rename "$service" "$service-$suffix"; done
if (( has_data )); then
  # Read-only, with all our writers stopped. Include SQLite journals and WAL.
  docker run --rm --pull=never --network none --entrypoint python --user 10001:10001 \
    --mount "type=volume,src=$volume,dst=/data,readonly" "$R0_IMAGE" -c '
import pathlib, sys, tarfile
root = pathlib.Path("/data/db")
with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as out:
    if root.exists():
        for item in root.iterdir():
            if item.name.startswith("audits.sqlite3") and item.is_file() and not item.is_symlink():
                out.add(item, arcname="db/" + item.name)
' > "$backup/database.tar.gz"
  tar -tzf "$backup/database.tar.gz" >/dev/null
fi
if [[ -d $live ]]; then mv -T -- "$live" "$backup/previous"; fi
mv -T -- "$next" "$live"
new_live=1
starting=1
bash "$live/run.sh" up
bash "$live/run.sh" status
trap - HUP INT TERM
trap 'rm -rf -- "$tmp"' EXIT
for service in "${old[@]}"; do
  docker rm "$service-$suffix" || echo "Old stopped container retained: $service-$suffix" >&2
done
echo "Deployment completed: $live"
