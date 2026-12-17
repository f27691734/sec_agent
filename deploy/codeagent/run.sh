#!/usr/bin/env bash
# Runs against an already imported image. No build, compose, or registry access.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
root="$(pwd -P)"
image="${R0_IMAGE:-sn0w1e/agent-base:py312-ca1.2615.02.05-r1}"
name="${SEC_AGENT_INSTANCE:-secagent-ca}"
port="${SEC_AGENT_PORT:-8089}"
bind="${SEC_AGENT_BIND:-127.0.0.1}"
[[ $bind == 127.0.0.1 || $bind == 0.0.0.0 ]] || exit 2
[[ $port =~ ^[1-9][0-9]{0,4}$ ]] && (( port <= 65535 )) || exit 2
[[ $name =~ ^[a-z][a-z0-9-]{1,38}$ ]] || exit 2
web="$name-web"
volume="$name-data"
label="secagent.ca.instance=$name"
only_local=(--pull=never --entrypoint python --label "$label")
common=("${only_local[@]}" --init --user 10001:10001 --security-opt no-new-privileges
        --cap-drop ALL --log-opt max-size=10m --log-opt max-file=3 --env PYTHONDONTWRITEBYTECODE=1)
app=(--mount "type=bind,src=$root/app,dst=/app,readonly" --workdir /app --env PYTHONPATH=/app/deps)
for key in AUDIT_RETENTION_DAYS AUDIT_UPLOAD_MIB AUDIT_EXPANDED_MIB AUDIT_FILE_MIB AUDIT_ENTRY_LIMIT; do
  if [[ -n ${!key:-} ]]; then app+=(--env "$key"); fi
done

# Keep operator files outside both the versioned bundle and the container mounts.
skills_dir() {
  local parent dir
  parent=$(dirname -- "$root")
  if [[ $root == */deploy/codeagent && -f "$root/../../scripts/package-codeagent.sh" ]]; then
    parent=$(dirname -- "$parent")
  fi
  dir=${SEC_AGENT_SKILLS_DIR:-"$parent/skills"}
  if [[ $dir != /* ]]; then
    echo "SEC_AGENT_SKILLS_DIR must be an absolute path." >&2
    return 1
  fi
  if [[ ! -d $dir ]]; then
    (umask 077 && mkdir -p -- "$dir") || return 1
  fi
  printf '%s\n' "$dir"
}

check_image() {
  docker image inspect "$image" --format '{{.Id}} {{.Os}}/{{.Architecture}}'
  [[ $(docker image inspect "$image" --format '{{.Os}}/{{.Architecture}}') == linux/amd64 ]]
}
offline_check() {
  local dir
  sha256sum --quiet --check SHA256SUMS
  head -1 revision.txt
  if dir=$(skills_dir); then
    printf 'Local skills directory: %s\n' "$dir"
  else
    echo "Local skills directory unavailable. Continuing without it." >&2
  fi
  check_image
  docker run --rm "${common[@]}" "${app[@]}" --network none "$image" launcher.py check
}
owned() {
  [[ $(docker inspect --type container -f '{{index .Config.Labels "secagent.ca.instance"}}' "$1" 2>/dev/null) == "$name" ]]
}
stop_owned() {
  if owned "$web"; then
    docker stop "$web"
    docker rm "$web"
  fi
}
case "${1:-check}" in
  skills-dir) skills_dir ;;
  check|smoke) offline_check ;;
  up)
    if docker container inspect "$web" >/dev/null 2>&1; then
      echo "Existing container: $web. Check status before upgrading." >&2
      exit 1
    fi
    offline_check
    docker volume inspect "$volume" >/dev/null 2>&1 || docker volume create --label "$label" "$volume"
    [[ $(docker volume inspect -f '{{index .Labels "secagent.ca.instance"}}' "$volume") == "$name" ]]
    docker run --rm "${only_local[@]}" --network none --user 0:0 --mount "type=volume,src=$volume,dst=/data" "$image" -c '
import os
if not os.path.lexists("/data/db"):
    os.mkdir("/data/db", 0o700)
    os.chown("/data/db", 10001, 10001)
'
    docker run -d --name "$web" "${common[@]}" "${app[@]}" \
      --network bridge -p "$bind:$port:8765" --mount "type=volume,src=$volume,dst=/data" \
      --env AUDIT_DATA_DIR=/data/db "$image" launcher.py serve
    docker exec "$web" python launcher.py status
    echo "http://$bind:$port"
    ;;
  status)
    docker ps -a --filter "label=$label" --format '{{.Names}} {{.Status}}'
    owned "$web" && docker exec "$web" python launcher.py status
    ;;
  verify)
    owned "$web" || exit 1
    docker exec "$web" python launcher.py verify
    ;;
  stop) stop_owned ;;
  *) echo 'Usage: bash run.sh skills-dir|check|smoke|up|status|verify|stop' >&2; exit 2 ;;
esac
