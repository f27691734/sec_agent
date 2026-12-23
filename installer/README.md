# Sec Agent 个人版 Windows 安装器

[下载 Windows x64 安装包](https://github.com/f27691734/sec_agent/raw/refs/heads/main/installer/dist/SecAgent-Setup-windows-x64.zip) · [安装包 SHA-256](dist/SHA256SUMS) · [发行镜像构建指南](../docs/personal-release.md)

适用于每人一台内网 Linux 服务器或虚拟机。Windows 10/11 x64 只需浏览器，优先使用 Edge 独立窗口，找不到 Edge 时调用默认浏览器。安装器不需要 Windows 管理员权限、WSL、Docker Desktop、Python 或 Go。EXE 未签名，分发前请按企业流程核对来源和摘要，必要时签名。

## 三步安装

1. **连接服务器**。解压 ZIP，双击 `SecAgent-Setup.exe`。填写 IPv4、SSH 端口、账号、密码、工作目录、监听 IP 和服务端口。账号预填 `root`，也可使用已有 Docker 权限的普通账号。无需为安装开启 root 远程登录。先与管理员核对 SSH 主机指纹，确认后才向服务器发送密码。安装器不保存 SSH 密码。
2. **选择镜像**。粘贴 Harbor 复制的完整发行镜像地址或 `docker pull` 命令。推荐使用仓库摘要。点击“检测连接”，或直接点“开始安装”自动检测。检测由服务器发起。若仓库不可达，会切换到本地上传。可以直接选用可信的单镜像 `docker save` 包（.tar、.tar.gz、.tgz），镜像经 SSH 传给服务器的 Docker，可能更新同名标签。源码压缩包、普通离线应用包和单独的 CodeAgent 基础镜像不适用。
3. **打开网页**。安装器先运行服务健康检查，再显示可复制的访问地址。使用内网直连时请先保存网页口令，进入网站后再进行本人的 CodeAgent 域控登录。

## 监听地址怎么选

| 选择 | 安装后如何访问 |
| --- | --- |
| `127.0.0.1`（默认） | 自动建立 SSH 隧道。浏览器访问 Windows 本机地址，本地端口已占用时自动另选。保留安装器窗口，关闭后隧道可能在约两分钟内断开。重新打开安装器，使用相同的服务器、目录、监听设置与端口即可重新连接。 |
| 服务器 IP | 只绑定该网卡，使用独立 HTTPS 网页口令。该地址须实际属于服务器。 |
| `0.0.0.0` | 绑定所有 IPv4 网卡。例如目标为 `192.0.2.20` 时返回 `https://192.0.2.20:8089`。仍需确认路由和防火墙允许本机访问。 |

直连使用新版个人镜像内置的 HTTPS 和全站访问保护。网页账号为 `secagent`，随机口令与 SSH 密码及域控凭据独立。安装器生成有效期一年的自签名证书，初次访问请核对浏览器证书的 SHA-256 指纹。请仅向可信网段开放端口。证书到期前请由管理员更换同路径证书和密钥并重启 Web 容器。浏览器可能缓存网页账号，请使用个人浏览器配置。

## 发布者须知

- 服务器需支持 Linux amd64、Docker Engine 20.10+、Bash、sha256sum、常用 GNU 工具与 SSH 密码认证。不支持只接受私钥、交互式二次验证或需临时 sudo 的账号。本机只连接指定的 SSH 地址。
- **使用本次提交或后续版本重新构建个人版发行镜像**，确保 `deploy/codeagent/launcher.py` 和 `run.sh` 的 HTTPS 支持一并打包。旧的个人镜像可使用回环模式。发布者可在 EXE 同目录添加一行纯文本 `image.txt`，内容为默认镜像路径，例如 `registry.example.org/team/agent-base:sec-agent-v1.0.0`。不填私有账号、密码或登录链接。
- 连接测试只访问仓库的 HTTPS `/v2/`。返回 401/403 表示服务可达，拉取权限由实际拉取判断。沿用服务器上该账号已有的 Docker 登录。若无 curl，会尝试直接拉取。拉取失败可切换到文件上传。离线导入仍需服务器能访问企业认证和内网模型服务。
- 仅使用受信任的镜像。发行镜像需含 `/opt/sec-agent-codeagent`、企业登录主机名、Sec Agent 镜像标签与包内文件校验清单。安装器检查这些内容与镜像架构，不验证发行者数字签名。请在分发渠道核对镜像摘要。
- 工作目录默认为 `/opt/sec-agent`，实际程序位于其下的 `sec-agent-codeagent`。Docker 镜像和数据卷使用服务器 Docker 数据目录，请单独确认空间。脚本不会覆盖已存在的安装目录和同名容器。安装前请确认本机无遗留的 `secagent-ca-data`、`secagent-ca-login` 等他人卷，请勿在不同用户之间复用服务器或登录目录。
- 已安装实例可在其程序目录中运行 `bash manage.sh status`、`bash manage.sh stop`、`bash manage.sh up`。请使用生成的 `manage.sh` 保留原监听及 TLS 设置。失败时先检查 `install.log`。私人 HTTPS 口令保存在受限的 `access/password`，证书和密钥也在 `access`。切勿将这些文件或数据卷打包分发。健康检查成功代表服务器容器正常，不保证跨网段可达，也不代表域控已经登录。

## 源码构建与测试

使用 Go 1.26.12 或兼容版本，在 `installer` 目录运行 `build.bat`。首次构建需要下载 go.sum 锁定的模块。Linux 交叉编译命令如下。

```bash
go mod verify
go generate .
go test ./...
go vet ./...
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -buildvcs=false -ldflags '-s -w -H=windowsgui' -o SecAgent-Setup.exe .
```

在 Linux 上执行 `go build -o /tmp/secagent-installer .` 后，可用 `CHROMIUM_BIN=/usr/bin/chromium python ../tests/installer_browser.py /tmp/secagent-installer` 运行模拟浏览器测试。Docker 集成测试默认跳过。只在一次性测试主机上显式设置 `SEC_AGENT_SYNTHETIC_DOCKER_SAVE` 指向含模拟 CLI 的个人版 docker save 文件方可运行。该测试会发布 19351 端口，并保留 Docker 镜像和测试卷。
