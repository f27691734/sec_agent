# Embedded in the installer. All variables are quoted and validated by Go.
# stdin carries the temporary TLS material, never the SSH password.
set -euo pipefail
umask 077
target="$base/sec-agent-codeagent"
fail() { printf '%s\n' "$1"; exit 1; }
[[ ! -e "$target" && ! -L "$target" ]] || fail occupied
for name in secagent-ca-web secagent-ca-cli; do
  if docker container inspect "$name" >/dev/null 2>&1; then fail occupied; fi
done
mkdir -p -- "$base"
stage=$(mktemp -d "$base/.sec-agent.XXXXXXXX")
cid=$(docker create --network none --pull=never --entrypoint python "$image" --version)
trap 'docker rm "$cid" >/dev/null 2>&1 || true' EXIT
docker cp "$cid:/opt/sec-agent-codeagent/." "$stage/" >/dev/null || fail bundle
cd -- "$stage"
[[ -f run.sh && -s login-hosts.txt && -f app/launcher.py && -f cli/ca_bridge/login.py ]] || fail bundle
sha256sum --quiet --check SHA256SUMS >/dev/null || fail bundle
printf '%s\n' "$image" > image.id
printf '%s %s %s\n' "$bind" "$port" "$origin" > installer.info
if [[ $bind != 127.0.0.1 ]]; then
  grep -q SEC_AGENT_ACCESS_DIR run.sh && grep -q SEC_AGENT_HTTPS app/launcher.py || fail old
  mkdir -m 700 access
  docker run --rm -i --network none --pull=never --user 0:0 --entrypoint python \
    --mount "type=bind,src=$stage/access,dst=/out" "$image" -c '
import json, os, sys
os.umask(0o077)
files = json.load(sys.stdin)
for name in ("key.pem", "cert.pem", "password"):
    path = os.path.join("/out", name)
    with open(path, "x") as f:
        f.write(files[name])
    os.chown(path, 10001, 10001)
os.chown("/out", 10001, 10001)
' >/dev/null || fail access
fi
cat > manage.sh <<'MANAGE'
#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
read -r bind port origin < installer.info
unset R0_IMAGE R0_CAC_DIR SEC_AGENT_LOGIN_HOSTS SEC_AGENT_ACCESS_DIR SEC_AGENT_WEB_ORIGIN
export SEC_AGENT_BIND="$bind" SEC_AGENT_PORT="$port" SEC_AGENT_INSTANCE=secagent-ca SEC_AGENT_CODEAGENT=on
if [[ $bind != 127.0.0.1 ]]; then
  export SEC_AGENT_ACCESS_DIR="$PWD/access" SEC_AGENT_WEB_ORIGIN="$origin"
fi
exec bash run.sh "$@"
MANAGE
cd -- "$base"
mv -Tn -- "$stage" "$target"
[[ ! -d $stage ]] || fail occupied
cd -- "$target"
bash manage.sh up </dev/null > install.log 2>&1 || fail start
bash manage.sh status </dev/null >> install.log 2>&1 || fail start
# Record resource identities for safe removal even after manage.sh stop.
{
  docker network inspect -f '{{.Id}}' secagent-ca-net
  docker volume inspect -f '{{.Name}} {{.CreatedAt}} {{index .Labels "secagent.ca.instance"}}' secagent-ca-data secagent-ca-login
} > installer.resources
echo ok
