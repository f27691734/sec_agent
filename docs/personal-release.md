# Sec Agent 1.0 个人版发布与安装

每人一台独立的 Linux amd64 服务器或虚拟机。发布者把运行环境和离线包做成一个镜像。使用者从 Harbor 拉取一次，在浏览器中用本人的企业账号授权。用户服务器无需 Git、Compose、Node、Python 或公网软件源。

Harbor 登录用于拉取镜像。CodeAgent 登录决定模型调用使用的账号。Sec Agent 网页本身没有多人鉴权，任何能访问它的人都可能查看项目数据或使用该实例的账号。请通过个人 SSH 隧道或有访问控制的 HTTPS 入口使用。

## 使用者安装

使用 Windows 时推荐[可视化安装器](../installer/README.md)。选择服务器 IP 或全部网卡时，需使用包含 HTTPS 访问保护的新版个人发行镜像。下面保留仅通过 SSH 隧道访问的手工安装方式。

准备 Docker、Bash、sha256sum 和内网证书。请向发布者索取完整的镜像地址及摘要。以下地址均为示例。在新服务器上替换前两行的值再执行，已有安装请先看升级章节。

```bash
REGISTRY=registry.example.org
IMAGE='registry.example.org/team/agent-base@sha256:替换为发布者给出的64位摘要'

docker login "$REGISTRY"
(
  set -euo pipefail
  umask 077
  mkdir -p "$HOME/sec-agent"
  cd "$HOME/sec-agent"
  mkdir release-1.0.0
  cd release-1.0.0
  docker pull "$IMAGE"
  cid=$(docker create --network none --pull=never "$IMAGE")
  trap 'docker rm "$cid" >/dev/null' EXIT
  docker cp "$cid:/opt/sec-agent-codeagent" .
  cd sec-agent-codeagent
  docker image inspect --format '{{.Id}}' "$IMAGE" > image.id
  bash run.sh up
  bash run.sh verify
)
```

`up` 会校验包内文件、平台、CLI 版本、参数与目录权限。`verify` 仅检查本地功能，无需提前登录。安装目录要保留，容器以只读方式挂载其中的应用文件。`image.id` 是本地镜像 ID，拉取时仍使用发布者提供的仓库摘要。

在自己的电脑上保持以下 SSH 连接。将 `user@my-vm` 换成本人的服务器。

```bash
ssh -N -L 127.0.0.1:8089:127.0.0.1:8089 user@my-vm
```

打开 <http://127.0.0.1:8089>，点击右上角 **登录 CodeAgent → 获取登录链接 → 前往域控登录**。核对企业域名，在新窗口完成登录。回到 Sec Agent 等待“已完成授权”，无需粘贴授权码。刷新原浏览器页面可以继续等待。授权请求约五分钟后超时，域控链接本身可能更早失效。

登录成功后，可在服务器验证内网模型连通性。最后一条命令会发送合成示例，消耗少量模型额度。

```bash
cd "$HOME/sec-agent/release-1.0.0/sec-agent-codeagent"
bash run.sh status
bash run.sh verify-agent
```

## 发布者构建

1. 在 Harbor 项目中用“复制拉取命令”取得镜像地址，取冒号标签之前的仓库路径。网页上的项目数字 ID 不能推导仓库地址。推荐在现有 `agent-base` 仓库中使用 `sec-agent-v1.0.0-rc.1`、`sec-agent-v1.0.0` 等独立标签，保留原基础镜像标签。
2. 在内网确认 `codeagent auth login` 打印的首个授权链接的 HTTPS 主机名。应当能在与 CLI 不同的电脑上打开并由 CLI 自动完成授权。多个可能的初始域名用逗号分隔，带非默认端口时保留端口。请勿复制整条临时链接。浏览器后续跳转经过的域名无需全部填入。
3. 使用干净的发布检出和可信基础镜像，构建机需要 Docker、Python 3.12+、Node.js x64 22.12+ 和 npm。基础镜像需要 Linux amd64、Python 3.12、Node.js 22+、企业 CA 和 `/home/runner/codeagentcli/codeagent`，允许 UID 10001 运行。基础镜像应按摘要拉取，核对其来源、历史层、环境变量和内部再分发许可。禁止从已登录的容器提交镜像。
4. 在仓库根目录执行下例。脚本使用 Git 中锁定的离线依赖，校验其摘要，并仅向 Docker 提交生成的包和 Dockerfile。它会拒绝在基础镜像常用位置发现非空登录目录的情况。该检查无法证明历史镜像层不含凭据。

```bash
REPO=registry.example.org/team/agent-base
BASE="$REPO@sha256:替换为可信基础镜像摘要"
HOSTS=login.example.org
VERSION=1.0.0
docker login registry.example.org
docker pull "$BASE"
python scripts/release_image.py --base "$BASE" --repository "$REPO" --version "$VERSION" --login-hosts "$HOSTS"
```

脚本仅构建本地镜像。先在隔离环境按安装步骤试用本地标签，跳过拉取步骤。验证后将同一镜像以候选标签推到 Harbor。

```bash
FINAL="$REPO:sec-agent-v$VERSION"
CANDIDATE="$FINAL-rc.1"
docker tag "$FINAL" "$CANDIDATE"
docker push "$CANDIDATE"
```

在第二台干净机器上按候选镜像的仓库摘要拉取验收。批准发布后，在发布机将已验收的摘要对应的镜像推为正式标签。核对 Harbor 中两个标签的摘要一致。禁止覆盖已经发布的标签。

```bash
TESTED="$REPO@sha256:替换为已通过验收的候选镜像摘要"
docker pull "$TESTED"
docker tag "$TESTED" "$FINAL"
docker push "$FINAL"
```

记录 Harbor 显示的清单摘要、源码提交、基础镜像 ID、包摘要和验收结果。发给同事的是仓库路径加 `@sha256:…` 和安装步骤。给使用者只读拉取权限，保护正式标签免于覆盖和自动清理。不要对外分发发布者的 `.cac`、登录链接、会话转录、源码包、报告、数据库、私有配置、SSH 密码或推送脚本。

## 发布前验收

- [ ] 首次空卷启动成功。用户电脑能访问企业授权页，CLI 容器能访问内网认证服务和模型。非交互式 CLI 将完整的 HTTPS 链接输出为一行，授权完成后退出码为 0。若只支持终端交互、手动粘贴验证码或浏览器回调用户电脑的 localhost，须先确认内网 CLI 的远程登录方式。
- [ ] 试用一次成功登录、取消、过期重试、错误主机名和浏览器刷新。第二个浏览器拿不到正在使用的链接。检查服务和代理日志不记录响应体或完整授权链接。确认认证服务中产生的调用确实属于试用者。
- [ ] 第二台机器使用另一账号安装，不继承发布者凭据和历史数据。检查 CLI 登录卷和 Web 数据卷各自的权限，确保 8091 不对外发布。旧版 Docker 的回环端口发布仍需配合主机防火墙，从另一台电脑确认不能直连 8089。
- [ ] 用非敏感示例检查任务创建、报告展示、导出和重建后的数据保留。发布前验证备份恢复。仅对已授权的项目启用模型调用，确认企业数据保留要求、磁盘空间、日志轮转和内网模型访问范围。
- [ ] 若合入其他工程版本，保留该版本已有的打包文件清单和入口，补入两个 `login.py` 以及 Vue 组件。确认 Web 和 CLI 同版，运行中不得更换账号。实际发布的版本必须单独完成上述验收。

## 维护与回退

- 个人版默认使用 `secagent-ca-login` 与 `secagent-ca-data` 两个 Docker 卷，仅 CLI 挂载前者。保持实例名不变，执行 `bash run.sh stop` 再 `bash run.sh up` 可重建容器，保留卷。重建后“CodeAgent 账号”只表示本地有凭据文件。若提示授权过期，请重新登录。取消正在进行的登录不会注销已有凭据。交接或退役机器时按企业流程撤销授权、处置数据卷和备份。
- 脚本默认不设置开机自启。重启主机后，已存在的容器可用 `docker start secagent-ca-cli secagent-ca-web` 恢复服务，再运行 `bash run.sh status`。当前 Git 版本不保证执行中任务跨重启续跑。升级前等待任务结束。
- 升级时先在新版本目录拉取和复制包，只运行 `bash run.sh check`。停止旧版，离线备份数据卷并保留旧安装目录和镜像摘要，再在新目录运行 `up`、`verify`。回退时先停新版。若数据库格式已经迁移，先恢复与旧版本匹配的备份。勿在运行目录直接覆盖文件。
- 若要沿用原登录目录，启动前明确指定 `R0_CAC_DIR` 为本人目录绝对路径，并在每次重建时保持一致。不要跨用户复用。环境变量 `R0_IMAGE` 优先于 `image.id`，从旧环境切换时检查旧变量。
- 允许网页登录时服务默认绑定 127.0.0.1。需要域名访问时，在同机配置只允许本人访问的 HTTPS 反向代理，保留外部 Host 和 Origin，设置 `SEC_AGENT_WEB_ORIGIN=https://my-vm.example.org`。不要缓存登录接口。来源校验和浏览器 Cookie 只保护授权请求，不能替代整站访问控制。
- 找不到登录按钮时查看 `/api/health` 的 `codeagent.browser_login`。核对启用了 CLI、两端版本一致、`login-hosts.txt` 或 `SEC_AGENT_LOGIN_HOSTS` 正确。只修正域名可在重建前设置后者，避免修改已校验文件。请勿通过关闭 TLS 校验排除证书问题。
