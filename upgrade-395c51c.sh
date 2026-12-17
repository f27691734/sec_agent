#!/usr/bin/env bash
# 在现有 sec-agent-codeagent 的父目录运行。升级期间请暂停提交任务。
set -Eeuo pipefail
umask 077
app=sec-agent-codeagent
pkg=sec-agent-codeagent-395c51c.tar.gz
sha=24a9a58a794f35835605594432fe13c58eaa465b2f845b132f9008bace83f5b4
base=${SEC_AGENT_BASE_URL:-https://raw.githubusercontent.com/f27691734/sec_agent/refs/tags/codeagent-395c51c}
export R0_IMAGE=${R0_IMAGE:-sn0w1e/agent-base:py312-ca1.2615.02.05-r1}
export R0_CAC_DIR=${R0_CAC_DIR:-"$PWD/login/.cac"}
export SEC_AGENT_SKILLS_DIR=${SEC_AGENT_SKILLS_DIR:-"$PWD/skills"}
export SEC_AGENT_INSTANCE=${SEC_AGENT_INSTANCE:-secagent-ca}
export SEC_AGENT_PORT=${SEC_AGENT_PORT:-8089}
web="$SEC_AGENT_INSTANCE-web"
volume="$SEC_AGENT_INSTANCE-data"
backup="${app}_bak_$(date +%Y%m%d_%H%M%S)"
fail() { echo "$*" >&2; exit 1; }
[[ -f $app/run.sh && ! -L $app ]] || fail "请进入现有安装目录的上一级再运行。"
[[ ! -e $backup && ! -e $backup.sqlite3 ]] || fail "备份名已存在。"
exec 9> .sec-agent-upgrade.lock
flock -n 9 || fail "已有升级在执行。"
[[ $(cat "$app/revision.txt") != 395c51c ]] || fail "已安装 395c51c，无需重复升级。"
tmp=$(mktemp -d "$PWD/upgrade.XXXXXXXX")
if [[ ! -f $pkg ]]; then
  curl -fSL --retry 2 --connect-timeout 15 "${base%/}/$pkg" -o "$tmp/$pkg"
  (cd "$tmp" && printf '%s  %s\n' "$sha" "$pkg" | sha256sum -c -)
  mv "$tmp/$pkg" "$pkg"
fi
printf '%s  %s\n' "$sha" "$pkg" | sha256sum -c -
tar -xzpf "$pkg" -C "$tmp"
[[ $(cat "$tmp/$app/revision.txt") == 395c51c ]] || fail "离线包版本不符。"
bash "$tmp/$app/run.sh" check
[[ $(docker volume inspect -f '{{index .Labels "secagent.ca.instance"}}' "$volume") == "$SEC_AGENT_INSTANCE" ]] || fail "原数据卷与实例不匹配。"
inspect() { docker inspect --type container -f "$1" "$web"; }
[[ $(inspect '{{index .Config.Labels "secagent.ca.instance"}}') == "$SEC_AGENT_INSTANCE" ]] || fail "请核对旧服务的实例名。"
[[ $(inspect '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}') == "$volume" ]] || fail "旧服务的数据卷不匹配。"
# 只沿用旧容器的一个 IPv4 映射，不扩大可访问范围。
binding=$(inspect '{{range (index .HostConfig.PortBindings "8765/tcp")}}{{.HostIp}}:{{.HostPort}}{{end}}')
ip=${binding%:*}
[[ $ip =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ && $binding == "$ip:$SEC_AGENT_PORT" ]] || fail "旧服务绑定与预期不符，请检查 SEC_AGENT_PORT。"
echo "沿用 $binding。服务没有内置鉴权，请限制到可信网络。"
old=run.sh
new=run.sh
if [[ $ip != 127.0.0.1 ]]; then
  [[ -f $app/run-lan.sh ]] || fail "缺少原 run-lan.sh，无法保证恢复旧绑定。"
  old=run-lan.sh
  new=run-lan.sh
  sed "s/127[.]0[.]0[.]1:/${ip}:/g" "$tmp/$app/run.sh" > "$tmp/$app/$new"
  grep -Fq -- "-p \"$ip:"'$port:8765"' "$tmp/$app/$new" || fail "端口映射校验失败。"
fi
docker exec "$web" python -c '
import sqlite3
db = sqlite3.connect("file:/data/db/audits.sqlite3?mode=ro", uri=True)
if db.execute("SELECT 1 FROM jobs WHERE status IN (?,?,?) LIMIT 1", ("uploading","queued","running")).fetchone():
    raise SystemExit("还有任务在运行，请等待任务结束。")
'
# 新版只增补表和列。失败时恢复程序，保留数据库快照，不强制覆盖任何新写入。
rollback() {
  local rc=$?
  trap - EXIT INT TERM
  set +e
  echo "升级失败，尝试恢复旧版。临时目录为 $tmp" >&2
  if [[ -d $backup ]]; then
    if [[ -d $app ]]; then
      bash "$app/run.sh" stop || { echo "新版停服失败，请检查容器。" >&2; exit 1; }
      mv -T "$app" "$tmp/failed" || exit 1
    fi
    mv -T "$backup" "$app" || exit 1
  fi
  if bash "$app/$old" up && bash "$app/run.sh" status; then
    echo "已恢复旧程序。" >&2
  else
    echo "请检查旧版容器、登录目录和数据库备份。" >&2
  fi
  exit "$rc"
}
bash "$app/run.sh" stop
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
docker run --rm --pull=never --network none --user 10001:10001 --entrypoint python \
  --mount "type=volume,src=$volume,dst=/data,readonly" "$R0_IMAGE" -c '
import shutil, sqlite3, sys, tempfile
with tempfile.TemporaryDirectory() as tmp:
    src = sqlite3.connect("file:/data/db/audits.sqlite3?mode=ro", uri=True)
    name = tmp + "/snapshot.db"
    dst = sqlite3.connect(name)
    src.backup(dst)
    if dst.execute("PRAGMA quick_check").fetchone() != ("ok",):
        raise SystemExit("数据库备份校验失败")
    dst.close()
    with open(name, "rb") as stream:
        shutil.copyfileobj(stream, sys.stdout.buffer)
' > "$tmp/snapshot.db"
[[ -s $tmp/snapshot.db ]] || fail "数据库备份为空。"
mv "$tmp/snapshot.db" "$backup.sqlite3"
mv -T "$app" "$backup"
mv -T "$tmp/$app" "$app"
bash "$app/$new" up
bash "$app/run.sh" status
bash "$app/run.sh" verify
trap - EXIT INT TERM
rmdir "$tmp" || true
echo "升级完成。旧程序备份为 $backup，数据库快照为 $backup.sqlite3。"
