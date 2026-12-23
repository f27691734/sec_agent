#!/usr/bin/env bash
# Runs against an already imported image. No build, compose, or registry access.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
root="$(pwd -P)"
if [[ -f "$root/login-hosts.txt" ]]; then
  SEC_AGENT_LOGIN_HOSTS="${SEC_AGENT_LOGIN_HOSTS:-$(<"$root/login-hosts.txt")}"
fi
export SEC_AGENT_LOGIN_HOSTS="${SEC_AGENT_LOGIN_HOSTS:-}"
image="${R0_IMAGE:-}"
if [[ -z $image && -f "$root/image.id" ]]; then
  image=$(<"$root/image.id")
  [[ $image =~ ^sha256:[0-9a-f]{64}$ ]] || { echo 'Invalid image.id' >&2; exit 2; }
fi
image="${image:-sn0w1e/agent-base:py312-ca1.2615.02.05-r1}"
name="${SEC_AGENT_INSTANCE:-secagent-ca}"
port="${SEC_AGENT_PORT:-8089}"
bind="${SEC_AGENT_BIND:-127.0.0.1}"
[[ $bind =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || exit 2
[[ $port =~ ^[1-9][0-9]{0,4}$ ]] && (( port <= 65535 )) || exit 2
[[ $name =~ ^[a-z][a-z0-9-]{1,38}$ ]] || exit 2
web="$name-web"
bridge="$name-cli"
network="$name-net"
login="${R0_CAC_DIR:-$(dirname -- "$root")/login/.cac}"
agent="${SEC_AGENT_CODEAGENT:-auto}"
case "$agent" in
  auto)
    agent=off
    if [[ ( -d $login || -n $SEC_AGENT_LOGIN_HOSTS ) && $image != python:* ]]; then agent=on; fi
    ;;
  on|off) ;;
  *) echo 'SEC_AGENT_CODEAGENT must be auto, on or off.' >&2; exit 2 ;;
esac
volume="$name-data"
label="secagent.ca.instance=$name"
only_local=(--pull=never --entrypoint python --label "$label")
common=("${only_local[@]}" --init --user 10001:10001 --security-opt no-new-privileges
        --cap-drop ALL --env PYTHONDONTWRITEBYTECODE=1)
app=(--mount "type=bind,src=$root/app,dst=/app,readonly" --workdir /app --env PYTHONPATH=/app/deps)
public_url="http://$bind:$port"
if [[ -n ${SEC_AGENT_ACCESS_DIR:-} ]]; then
  [[ $SEC_AGENT_ACCESS_DIR == /* && -d $SEC_AGENT_ACCESS_DIR && ! -L $SEC_AGENT_ACCESS_DIR &&
     ${SEC_AGENT_WEB_ORIGIN:-} == https://* ]] || { echo 'Invalid HTTPS settings' >&2; exit 2; }
  app+=(--mount "type=bind,src=$SEC_AGENT_ACCESS_DIR,dst=/access,readonly"
        --env SEC_AGENT_HTTPS=1 --env SEC_AGENT_WEB_ORIGIN)
  public_url="$SEC_AGENT_WEB_ORIGIN"
elif [[ $bind != 127.0.0.1 && $bind != 0.0.0.0 ]]; then
  echo 'A specific LAN address requires HTTPS settings.' >&2
  exit 2
fi
login_mount="type=bind,src=$login,dst=/home/runner/.cac"
personal=0
if [[ -n $SEC_AGENT_LOGIN_HOSTS && $agent == on ]]; then
  if [[ $bind != 127.0.0.1 && -z ${SEC_AGENT_ACCESS_DIR:-} ]]; then
    echo "Browser login requires loopback or protected HTTPS." >&2
    exit 2
  fi
  if [[ -z ${R0_CAC_DIR:-} ]]; then
    personal=1
    login_mount="type=volume,src=$name-login,dst=/home/runner/.cac,volume-nocopy"
  fi
  if [[ -z ${SEC_AGENT_ACCESS_DIR:-} ]]; then app+=(--env SEC_AGENT_WEB_ORIGIN); fi
fi
cli=(--mount "type=bind,src=$root/cli,dst=/bridge,readonly" --workdir /bridge
     --mount "$login_mount" --env HOME=/home/runner --env SEC_AGENT_LOGIN_HOSTS
     --env AUDIT_CODEAGENT_BIN=/home/runner/codeagentcli/codeagent
     --env "REVIEW_IDLE_SECONDS=${REVIEW_IDLE_SECONDS:-0}")
if [[ $agent == on ]]; then
  app+=(--env AUDIT_RUNTIME=codeagent --env AUDIT_WORKFLOW_MODE=controls)
  if [[ -n ${AUDIT_CONTROLS_FILE:-} ]]; then
    app+=(--mount "type=bind,src=$AUDIT_CONTROLS_FILE,dst=/policy.json,readonly" --env AUDIT_CONTROLS_FILE=/policy.json)
  fi
fi
for key in AUDIT_RETENTION_DAYS AUDIT_UPLOAD_MIB AUDIT_EXPANDED_MIB AUDIT_FILE_MIB AUDIT_ENTRY_LIMIT AUDIT_REPORT_MIB; do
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
  if [[ $personal == 1 ]]; then
    docker volume inspect "$name-login" >/dev/null 2>&1 || docker volume create --label "$label" "$name-login"
    [[ $(docker volume inspect -f '{{index .Labels "secagent.ca.instance"}}' "$name-login") == "$name" ]]
    docker run --rm "${only_local[@]}" --network none --user 0:0 \
      --mount "type=volume,src=$name-login,dst=/login,volume-nocopy" "$image" -c '
import os
if os.stat("/login").st_uid == 0 and not os.listdir("/login"):
    os.chmod("/login", 0o700)
    os.chown("/login", 10001, 10001)
'
  elif [[ $agent == on ]]; then
    # ca_bridge.cli.check_login verifies UID 10001 and mode 0700 inside the
    # container, where the mapped UID is authoritative even on rootless Docker.
    [[ $login == /* && -d $login && ! -L $login ]] ||
      { echo "Invalid CodeAgent login directory: $login" >&2; exit 2; }
  fi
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
  echo "CodeAgent: $agent"
  docker run --rm "${common[@]}" "${app[@]}" --network none "$image" launcher.py check
  if [[ $agent == on ]]; then
    docker run --rm "${common[@]}" "${cli[@]}" --network none "$image" -m ca_bridge.server check
  fi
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
    if [[ $agent == off ]]; then echo 'CodeAgent is disabled. Use check for offline checks.' >&2; exit 1; fi
    check_image
    if owned "$bridge"; then echo 'Use verify-agent with a running service.' >&2; exit 1; fi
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
    docker volume inspect "$volume" >/dev/null 2>&1 || docker volume create --label "$label" "$volume"
    [[ $(docker volume inspect -f '{{index .Labels "secagent.ca.instance"}}' "$volume") == "$name" ]]
    docker run --rm "${only_local[@]}" --network none --user 0:0 --mount "type=volume,src=$volume,dst=/data" "$image" -c '
import os
if not os.path.lexists("/data/db"):
    os.mkdir("/data/db", 0o700)
    os.chown("/data/db", 10001, 10001)
'
    if [[ $agent == on ]]; then
      docker network inspect "$network" >/dev/null 2>&1 || docker network create --internal --label "$label" "$network"
      [[ $(docker network inspect -f '{{index .Labels "secagent.ca.instance"}}' "$network") == "$name" ]]
      AUDIT_CODEAGENT_KEY=$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
      export AUDIT_CODEAGENT_KEY
      app+=(--env AUDIT_CODEAGENT_KEY)
      docker run -d --name "$bridge" "${common[@]}" "${cli[@]}" --env AUDIT_CODEAGENT_KEY \
        --network "$network" --network-alias codeagent "$image" -m ca_bridge.server serve
      docker network connect "${R0_NETWORK:-bridge}" "$bridge"
    fi
    docker run -d --name "$web" "${common[@]}" "${app[@]}" \
      --network bridge -p "$bind:$port:8765" --mount "type=volume,src=$volume,dst=/data" \
      --env AUDIT_DATA_DIR=/data/db "$image" launcher.py serve
    if [[ $agent == on ]]; then docker network connect "$network" "$web"; fi
    docker exec "$web" python launcher.py status
    echo "$public_url"
    ;;
  status)
    docker ps -a --filter "label=$label" --format '{{.Names}} {{.Status}}'
    owned "$web" && docker exec "$web" python launcher.py status
    ;;
  verify|verify-agent)
    owned "$web" || exit 1
    docker exec "$web" python launcher.py "$1"
    ;;
  stop) stop_owned ;;
  *) echo 'Usage: bash run.sh skills-dir|check|smoke|up|status|verify|verify-agent|stop' >&2; exit 2 ;;
esac
