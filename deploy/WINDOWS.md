# Windows 本机运行和 Linux 离线部署

以下命令适用于 Windows 10/11 x64、标准版 Python 3.13 x64 和 Node.js x64 22.12 及以上版本。Node.js 安装时保留 npm。打包无需安装 Git、WSL、Docker Desktop 或 pip 包。推送需要系统的 OpenSSH 客户端，可在 Windows 的“可选功能”中安装。

## 在本机启动

用 CMD 进入项目根目录。此目录直接包含 `frontend`、`backend`、`deploy` 和 BAT 文件。如果使用 Git 克隆，先用 `git pull --ff-only` 更新。下载 ZIP 时，请解压完整目录，包括 `deploy/offline`。

```bat
cd /d D:\secagent
python --version
node -v
npm.cmd -v
local.bat
```

浏览器访问 http://127.0.0.1:8765 ，接口文档在 http://127.0.0.1:8765/docs 。服务前台运行，按 Ctrl+C 退出。端口被占用时使用 `local.bat --port 8766`。本机数据默认保存在项目下的 `.audit-data`，保留期沿用应用配置。本机启动默认只提供手动审计与威胁建模。CodeAgent 入口由服务器端桥接提供，Windows 无需安装 CLI。

## 打包

```bat
cd /d D:\secagent
pack.bat
```

脚本使用临时目录构建网页，把 Linux x86_64 的 CPython 3.12 依赖、网页、后端、文件规划器和 CodeAgent 桥接代码装入 `work\releases\sec-agent-codeagent-版本.tar.gz`。同目录有 `.sha256` 校验文件。没有 Git 版本信息时文件名以 `-local.tar.gz` 结尾。手工部署请参考 [Linux 离线部署说明](codeagent/README.md)。

## 一键推送与升级

目标主机需要 Linux amd64、Bash、GNU tar、sha256sum、flock、SSH 服务、Docker 和一个本机已有的 Python 3.12 镜像。SSH 账号需有部署目录写权限和 Docker 使用权限。默认镜像为 `sn0w1e/agent-base:py312-ca1.2615.02.05-r1`，也可以在配置中指定已导入的 `python:3.12-trixie`。镜像须支持以 UID 10001 运行且兼容 glibc。服务器不拉镜像，不联网装包。

```bat
cd /d D:\secagent
ssh -V
push.bat
```

首次运行输入服务器 IP、SSH 用户和部署父目录，默认用户为 root、默认目录为 `/srv/sec-agent`。例如现有启动文件是 `/data/services/sec-agent-codeagent/run.sh`，父目录就填 `/data/services`。路径必须是绝对路径，结尾不带斜杠。后续运行自动读取项目根目录的 `deploy.local.json`。

非默认端口或首次就要修改参数时，可在第一次推送前运行 `copy deploy.example.json deploy.local.json`，用记事本编辑这个本地文件，然后运行 `push.bat`。请勿覆盖已有配置。

| 字段 | 用途 |
| --- | --- |
| `host`、`user`、`ssh_port` | IPv4 或主机名、SSH 用户和端口（默认 22） |
| `remote_dir` | 存放安装目录、备份和上传包的父目录 |
| `image` | 服务器本地镜像名及标签 |
| `codeagent` | 默认 `auto`。已有登录目录且镜像名不以 `python:` 开头时启用。设为 `on` 可要求部署必须通过桥接检查，`off` 仅启动 Web |
| `login_dir` | 默认为空，使用服务器上的 `remote_dir/login/.cac`。可填现有登录目录的绝对路径 |
| `instance` | 实例名。升级须与旧实例一致，默认 `secagent-ca` |
| `web_port`、`bind` | 宿主机端口和监听地址，默认 `8089` 和 `127.0.0.1` |

首次 SSH 连接请与管理员核对主机指纹。密码由 OpenSSH 在终端提示输入，输入时不显示字符，也可直接使用已配置的 SSH 密钥。配置文件不接受密码字段，已加入 Git 忽略列表。上传流只包含应用包。本地数据库、SSH 配置、登录目录、自定义 Skill 和源代码项目包均不随应用分发。

- `push.bat` 自动重新打包，校验上传结果，锁定部署目录，执行离线检查后再升级。无需先运行 `pack.bat`。
- `push.bat --upload-only` 只把完整性校验通过的包放到远端 `releases/`，不操作 Docker。
- 服务默认只绑定服务器回环地址。在 Windows 另开一个 CMD，执行推送成功时打印的 SSH 隧道命令，例如 `ssh -p 22 -N -L 8089:127.0.0.1:8089 root@服务器IP`。保持窗口打开，访问 http://127.0.0.1:8089 。如本地 8089 被占用，可将命令中的第一个 8089 改为 18089 并访问本地 18089。
- 如需内网直连，可把 `bind` 改为 `0.0.0.0` 后重新推送。服务无内置登录，请通过防火墙或认证代理限制访问，不要暴露到公网。

## 只更新前端

适用于已通过 `run.sh` 部署且 Web 容器正在运行的实例。先把最新界面代码合入本机的 `frontend` 目录，再从 Windows CMD 执行。

```bat
cd /d D:\secagent
push-frontend.bat
```

这等同于 `push.bat --frontend-only`，复用 `deploy.local.json` 和原版 `push.bat` 的 SSH 登录方式。若手动合并部署脚本，只需新增 `push-frontend.bat`、`deploy\codeagent\receive-frontend.sh`，并合入 `scripts\offline.py` 的改动。保留本机的 `push.bat` 和连接配置。接收脚本随 SSH 命令发送，无需手动复制到服务器。

脚本离线构建本地 Vue 代码，仅上传首页和静态资源。服务器核对实例、挂载路径和包校验值，与全量部署共用部署锁。脚本先安装新资源，随后切换首页、同步 `SHA256SUMS`，再通过容器内的 HTTP 服务校验页面和资源。校验失败时恢复原首页和校验清单。旧资源留给已打开的页面使用，直到下次全量部署。

更新期间 Web 和 CLI 容器继续运行，任务数据、登录目录和服务端代码保持原样。成功后按 Ctrl+F5 刷新页面。若改动依赖新版后端接口，请等运行中的任务结束后再用 `push.bat` 全量升级。

## 验证 CodeAgent

原有配置文件缺少上述两个新字段时采用默认值。使用带 CodeAgent CLI 和 Node.js 22+ 的内网镜像。普通 Python 镜像仅适用于单独的 Web 服务。若现有安装位于 `/data_disk/w00918904/sec_agent/sec-agent-codeagent`，将 `remote_dir` 保持为 `/data_disk/w00918904/sec_agent`，登录目录默认取同级的 `login/.cac`。

推送成功后，在服务器解压目录中执行 `bash run.sh status`。若需验证内网模型，执行 `bash run.sh verify-agent`。这会发送一个合成 Python 示例，输出实际模型和调用信息，完成后删除测试任务。自定义实例名需要先设置相同的 `SEC_AGENT_INSTANCE`。详细要求见 [Linux 离线部署说明](codeagent/README.md)。

## 升级和恢复

升级会短暂停服，请避开上传和编辑时段。脚本检查现有容器标签和挂载目录，拒绝替换其他实例。先检查所需的运行组件，再替换同实例的容器。启用桥接时会同时启动新版 Web 和 CLI 容器。现有数据库卷、登录目录和自定义 Skill 目录保留。已有 CLI 容器时，自动模式要求新桥接通过检查，以免升级时意外停用。

升级前的应用目录保留在 `backups/时间戳.随机串/previous`，已有卷中的 SQLite 数据库及相关日志备份在同级的 `database.tar.gz`。备份可能包含内部报告，请限制目录访问并按内网要求清理过期备份。脚本不会自动清理备份。

新容器启动失败时，脚本尝试切回原目录并重启先前运行的容器。它不会自动覆盖数据库。若恢复检查失败，请查看部署日志和 `docker logs --tail 60 secagent-ca-web`，确认备份后再处理。出现 SSH 断连或服务器断电时，先检查容器与目录状态再重试。

## 不使用 BAT 的等效命令

```bat
python -X utf8 scripts\offline.py local
python -X utf8 scripts\offline.py pack
python -X utf8 scripts\offline.py push
python -X utf8 scripts\offline.py push --upload-only
python -X utf8 scripts\offline.py push --frontend-only
```

PowerShell 中可用 `.\local.bat`、`.\pack.bat`、`.\push.bat` 和 `.\push-frontend.bat`。批处理文件默认在结束时暂停以便双击查看输出，自动化环境可设置 `SEC_AGENT_NO_PAUSE=1`。
