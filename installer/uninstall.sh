# Embedded, executed over the verified SSH connection. The preview and the
# confirmed action both inventory the same resources before any mutation.
set -euo pipefail
fail() { printf '%s\n' "$1"; exit 1; }
target="$base/sec-agent-codeagent"
[[ -d $target ]] || fail absent
cd -P -- "$target" || fail directory
[[ $PWD == "$target" && -w . && -w .. ]] || fail directory
for item in installer.info image.id manage.sh run.sh SHA256SUMS app/launcher.py cli/ca_bridge/login.py; do
  [[ -f $item && ! -L $item ]] || fail directory
done
[[ -d app && -d cli && ! -L app && ! -L cli && ! -L access && ! -L installer.resources ]] || fail directory
image=$(<image.id)
[[ $image =~ ^sha256:[0-9a-f]{64}$ && -s installer.info ]] || fail directory
# Never descend into a bind mount or an operator's additional files.
while read -r _ _ _ _ raw _; do
  printf -v mount '%b' "$raw"
  [[ $mount != "$target" && $mount != "$target/"* ]] || fail directory
done < /proc/self/mountinfo
shopt -s dotglob nullglob
for item in *; do
  case "$item" in
    app|cli|access|SHA256SUMS|README.md|run.sh|revision.txt|login-hosts.txt|image.id|installer.info|installer.resources|install.log|manage.sh) ;;
    *) fail extra ;;
  esac
  [[ ! -L "$item" ]] || fail directory
done
# Only files listed in the installed package may be removed from app and cli.
files=$(find ./app ./cli ! -type d -print | LC_ALL=C sort) || fail extra
known=$(cut -c67- SHA256SUMS | LC_ALL=C sort) || fail extra
extra=$(LC_ALL=C comm -23 <(printf '%s\n' "$files") <(printf '%s\n' "$known")) || fail extra
[[ -z $extra ]] || fail extra

instance=secagent-ca
web="$instance-web"
cli="$instance-cli"
net="$instance-net"
data="$instance-data"
login="$instance-login"
docker version --format '{{.Server.Version}}' >/dev/null || fail docker
names=$(docker ps -a --format '{{.Names}}') || fail docker
ids=()
cliID=
for name in "$web" "$cli"; do
  if ! grep -Fxq -- "$name" <<<"$names"; then continue; fi
  id=$(docker container inspect -f '{{.Id}}' "$name") || fail conflict
  [[ $id =~ ^[0-9a-f]{64}$ ]] || fail conflict
  stamp=$(docker container inspect -f '{{index .Config.Labels "secagent.ca.instance"}} {{.Image}}' "$id")
  [[ $stamp == "$instance $image" ]] || fail conflict
  mounts=$(docker container inspect -f '{{range .Mounts}}{{.Destination}} {{.Type}} {{if eq .Type "bind"}}{{.Source}}{{else}}{{.Name}}{{end}}{{println}}{{end}}' "$id")
  if [[ $name == "$web" ]]; then
    grep -Fxq "/data volume $data" <<<"$mounts" || fail conflict
    grep -Fxq "/app bind $target/app" <<<"$mounts" || fail conflict
  else
    grep -Fxq "/bridge bind $target/cli" <<<"$mounts" || fail conflict
    grep -Fxq "/home/runner/.cac volume $login" <<<"$mounts" || fail conflict
    cliID=$id
  fi
  ids+=("$id")
done

nets=$(docker network ls --format '{{.Name}}') || fail docker
netID=
if grep -Fxq "$net" <<<"$nets"; then
  netID=$(docker network inspect -f '{{.Id}}' "$net")
  [[ $(docker network inspect -f '{{index .Labels "secagent.ca.instance"}}' "$netID") == "$instance" ]] || fail conflict
  connected=$(docker network inspect -f '{{range $id, $v := .Containers}}{{$id}} {{end}}' "$netID")
  for id in $connected; do
    [[ " ${ids[*]} " == *" $id "* ]] || fail shared
  done
fi

vols=$(docker volume ls --format '{{.Name}}') || fail docker
volumes=()
stampVolume() { docker volume inspect -f '{{.Name}} {{.CreatedAt}} {{index .Labels "secagent.ca.instance"}}' "$1"; }
stamps=()
for v in "$data" "$login"; do
  if ! grep -Fxq "$v" <<<"$vols"; then continue; fi
  stamp=$(stampVolume "$v")
  [[ $stamp == "$v "*' '"$instance" ]] || fail conflict
  users=$(docker ps -aq --no-trunc --filter "volume=$v") || fail docker
  for id in $users; do
    [[ " ${ids[*]} " == *" $id "* ]] || fail shared
  done
  # Older installers have no receipt. Require a matching mount in that case.
  if [[ $purge == yes && -z $users ]]; then
    [[ -f installer.resources ]] && grep -Fxq "$stamp" installer.resources || fail detached
  fi
  volumes+=("$v")
  stamps+=("$stamp")
done
if [[ -n $netID && ${#ids[@]} == 0 ]]; then
  if [[ ! -f installer.resources ]] || ! grep -Fxq "$netID" installer.resources; then
    netID=""  # no evidence this detached network belongs to this directory
  fi
fi
identity=$(printf '%s\n' "$(stat -c '%d:%i' .)" "$image" "${ids[@]}" "$netID" "${stamps[@]}" | sha256sum | cut -d' ' -f1)
if [[ $action == preview ]]; then echo "$identity"; exit 0; fi
[[ $action == remove && $identity == "$expected" ]] || fail changed

# The original installer makes the access directory private to UID 10001.
# A non-root SSH account may need that same UID to unlink the three TLS files.
if [[ -d access && ( ! -w access || ! -x access || ! -r access ) ]]; then
  [[ $(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.title"}}' "$image") == 'Sec Agent' ]] || fail access
  helper=(docker run --rm --pull=never --network none --read-only --cap-drop ALL --security-opt no-new-privileges --user 10001:10001 --mount "type=bind,src=$target/access,dst=/out" --entrypoint python "$image" -I -c)
  "${helper[@]}" 'import os, sys
if os.stat("/out").st_uid != os.getuid(): sys.exit(1)
for name in os.listdir("/out"):
    if name not in {"key.pem","cert.pem","password"} or not os.path.isfile("/out/"+name) or os.path.islink("/out/"+name): sys.exit(1)' || fail access
elif [[ -d access ]]; then
  for file in access/*; do
    case "$file" in access/key.pem|access/cert.pem|access/password) ;; *) fail extra ;; esac
    [[ -f $file && ! -L $file ]] || fail extra
  done
fi
# Save the validated resource identities so an interrupted removal is retryable.
if [[ -n $cliID ]]; then
  receipt=$(mktemp ./.receipt.XXXXXXXX)
  printf '%s\n' "$netID" "${stamps[@]}" > "$receipt"
  mv -T -- "$receipt" installer.resources
fi
for id in "${ids[@]}"; do
  docker stop "$id" >/dev/null && docker rm "$id" >/dev/null || fail partial
done
if [[ -n $netID ]]; then docker network rm "$netID" >/dev/null || fail partial; fi
if [[ -d access ]]; then
  if [[ -n ${helper[0]:-} ]]; then
    "${helper[@]}" 'import os
for name in ("key.pem","cert.pem","password"):
    try: os.unlink("/out/"+name)
    except FileNotFoundError: pass' || fail partial
  else
    rm -f -- access/key.pem access/cert.pem access/password || fail partial
  fi
  rmdir -- access || fail partial
fi
if [[ $purge == yes ]]; then
  for i in "${!volumes[@]}"; do
    v=${volumes[i]}
    [[ $(stampVolume "$v") == "${stamps[i]}" ]] || fail changed
    docker volume rm "$v" >/dev/null || fail partial
  done
fi
# Only remove the fixed program tree. Never delete the chosen working directory.
[[ $(pwd -P) == "$target" ]] || fail changed
rm -r --one-file-system -- app cli || fail partial
rm -f -- README.md SHA256SUMS run.sh revision.txt login-hosts.txt image.id installer.info installer.resources install.log manage.sh || fail partial
rmdir -- "$target" || fail partial
echo ok
