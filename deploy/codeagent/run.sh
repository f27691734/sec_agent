#!/usr/bin/env bash
# Runs against an already imported image. No build, compose, or registry access.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
root="$(pwd -P)"
image="${R0_IMAGE:-sn0w1e/agent-base:py312-ca1.2615.02.05-r1}"
name="${SEC_AGENT_INSTANCE:-secagent-ca}"
port="${SEC_AGENT_PORT:-8089}"
[[ $name =~ ^[a-z][a-z0-9-]{1,38}$ ]] || exit 2
network="$name-net"
web="$name-web"
bridge="$name-cli"
volume="$name-data"
label="secagent.ca.instance=$name"
only_local=(--pull=never --entrypoint python --label "$label")
common=("${only_local[@]}" --init --user 10001:10001 --security-opt no-new-privileges
        --cap-drop ALL --log-opt max-size=10m --log-opt max-file=3 --env PYTHONDONTWRITEBYTECODE=1)
app=(--mount "type=bind,src=$root/app,dst=/app,readonly" --workdir /app --env PYTHONPATH=/app/deps
     --env AUDIT_STANDARDS_MAX_BLOCKS --env AUDIT_STANDARDS_TIMEOUT_SECONDS
     --env AUDIT_RUNTIME=codeagent --env "AUDIT_WORKFLOW_MODE=${AUDIT_WORKFLOW_MODE:-controls}")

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
  [[ -n ${R0_CAC_DIR:-} && $R0_CAC_DIR == /* && -d $R0_CAC_DIR && ! -L $R0_CAC_DIR ]] ||
    { echo 'Set R0_CAC_DIR to an absolute, dedicated login directory' >&2; exit 2; }
  [[ $(stat -c '%u:%a' "$R0_CAC_DIR") == 10001:700 ]] ||
    { echo 'cac_permissions_invalid (expected 10001:700)' >&2; exit 2; }
  cli=(--mount "type=bind,src=$root/cli,dst=/bridge,readonly" --workdir /bridge
       --mount "type=bind,src=$R0_CAC_DIR,dst=/home/runner/.cac"
       --env AUDIT_CODEAGENT_BIN=/home/runner/codeagentcli/codeagent
       --env "REVIEW_IDLE_SECONDS=${REVIEW_IDLE_SECONDS:-480}"
       --memory 2g --cpus 1 --pids-limit 128)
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
  docker run --rm "${common[@]}" "${cli[@]}" --network none "$image" -m ca_bridge.server check
}
owned() {
  [[ $(docker inspect --type container -f '{{index .Config.Labels "secagent.ca.instance"}}' "$1" 2>/dev/null) == "$name" ]]
}
stop_owned() {
  for container in "$web" "$bridge"; do
    if owned "$container"; then
      docker stop "$container"
      docker rm "$container"
    fi
  done
}
case "${1:-check}" in
  skills-dir) skills_dir ;;
  check) offline_check ;;
  smoke)
    check_image
    if owned "$bridge"; then
      echo 'Use verify with a running service. Do not share the login with a second CLI.' >&2
      exit 1
    fi
    docker run --rm "${common[@]}" "${cli[@]}" --network "${R0_NETWORK:-bridge}" "$image" -m ca_bridge.server smoke
    ;;
  up)
    for container in "$web" "$bridge"; do
      if docker container inspect "$container" >/dev/null 2>&1; then
        echo "Existing container: $container. Check status before upgrading." >&2
        exit 1
      fi
    done
    offline_check
    docker network inspect "$network" >/dev/null 2>&1 || docker network create --internal --label "$label" "$network"
    [[ $(docker network inspect -f '{{index .Labels "secagent.ca.instance"}}' "$network") == "$name" ]]
    docker volume inspect "$volume" >/dev/null 2>&1 || docker volume create --label "$label" "$volume"
    [[ $(docker volume inspect -f '{{index .Labels "secagent.ca.instance"}}' "$volume") == "$name" ]]
    docker run --rm "${only_local[@]}" --network none --user 0:0 --mount "type=volume,src=$volume,dst=/data" "$image" -c '
import os
if not os.path.lexists("/data/db"):
    os.mkdir("/data/db", 0o700)
    os.chown("/data/db", 10001, 10001)
'
    if [[ -z ${AUDIT_CODEAGENT_KEY:-} ]]; then
      AUDIT_CODEAGENT_KEY=$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
    fi
    export AUDIT_CODEAGENT_KEY
    [[ ${#AUDIT_CODEAGENT_KEY} -ge 32 ]] || { echo bridge_key_invalid >&2; exit 2; }
    docker run -d --name "$bridge" "${common[@]}" "${cli[@]}" --env AUDIT_CODEAGENT_KEY \
      --network "$network" --network-alias codeagent "$image" -m ca_bridge.server serve
    docker network connect "${R0_NETWORK:-bridge}" "$bridge"
    if [[ -n ${AUDIT_CONTROLS_FILE:-} ]]; then
      app+=(--mount "type=bind,src=$AUDIT_CONTROLS_FILE,dst=/policy.json,readonly" --env AUDIT_CONTROLS_FILE=/policy.json)
    fi
    docker run -d --name "$web" "${common[@]}" "${app[@]}" --env AUDIT_CODEAGENT_KEY \
      --network bridge -p "127.0.0.1:$port:8765" --mount "type=volume,src=$volume,dst=/data" \
      --env AUDIT_DATA_DIR=/data/db "$image" launcher.py serve
    docker network connect "$network" "$web"
    docker exec "$web" python launcher.py status
    echo "http://127.0.0.1:$port"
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
