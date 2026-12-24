# SecLens 个人版 Windows 安装器

[下载 Windows x64 安装包](https://github.com/f27691734/sec_agent/raw/refs/heads/main/installer/dist/SecAgent-Setup-windows-x64.zip) · [安装包 SHA-256](dist/SHA256SUMS) · [发行镜像构建指南](../docs/personal-release.md)

安装器 1.0.4 在同一个窗口提供安装和卸载。左侧插画已内置，离线也能显示。窗口使用自定义标题栏、1 像素灰色细边和圆角。Windows 11 在普通窗口下提供原生圆角和阴影，最大化后窗口贴合屏幕边缘。Windows 10 的窗口外沿可能仍为直角。

适用于 Windows 10/11 x64 和每人一台内网 Linux 服务器或虚拟机。Windows 需要 Microsoft Edge WebView2 运行时。缺少组件时请从公司软件中心安装。安装器以当前用户权限启动，不需要 WSL、Docker Desktop、Python 或 Go。

拖动顶栏空白处可以移动窗口，双击可以最大化或还原。右上角提供最小化、最大化和关闭。使用 SSH 隧道时可以最小化窗口保持连接。点击“打开 SecLens”会在默认浏览器访问安装完成的服务。

[安装界面](https://github.com/f27691734/sec_agent/blob/main/installer/preview.png) · [卸载确认](https://github.com/f27691734/sec_agent/blob/main/installer/uninstall.png)（Chromium 使用 Wails 运行库和模拟窗口接口渲染）。

## 三步安装

1. **连接服务器**。解压 ZIP，双击 `SecAgent-Setup.exe`。填写 IPv4、SSH 端口、账号、密码和工作目录。可在“高级设置”选择监听 IP 和服务端口。账号预填 `root`，也可使用已有 Docker 权限的普通账号。无需为安装开启 root 远程登录。先与管理员核对 SSH 主机指纹，确认后才向服务器发送密码。
2. **选择镜像**。粘贴 Harbor 复制的完整发行镜像地址或 `docker pull` 命令。推荐使用仓库摘要。点击“检测连接”，或直接点“开始安装”自动检测。检测由服务器发起。若仓库不可达，会切换到本地上传。可以直接选用可信的单镜像 `docker save` 包（.tar、.tar.gz、.tgz），镜像经 SSH 传给服务器的 Docker，可能更新同名标签。源码压缩包、普通离线应用包和单独的 CodeAgent 基础镜像不适用。
3. **打开网页**。安装器先运行服务健康检查，再显示可复制的访问地址。使用内网直连时请先保存网页口令，进入网站后再进行本人的 CodeAgent 域控登录。

## 自动回填与记住密码

再次打开时自动回填上次有效的服务器 IP、SSH 端口和账号、工作目录、监听地址、服务端口和镜像地址。本地镜像包需重新选择。配置保存在当前 Windows 用户的 `%LOCALAPPDATA%\SecLens\config.json`，不写入 EXE。

“记住密码”默认关闭。勾选后，SSH 登录成功才会使用当前 Windows 用户的 DPAPI 加密保存 SSH 密码。下次密码框提示“已保存”，留空即可复用，输入新密码可在登录成功后替换。复用时会检查服务器、SSH 端口、账号和主机指纹。指纹变化时请先向管理员核实。取消勾选可清除已保存的 SSH 密码。请勿分发个人配置文件。网页口令和 CodeAgent 登录信息不会写入该配置。

## 卸载

1. 确认没有需要继续运行的任务。打开同一个 EXE，核对服务器和原工作目录，必要时填写 SSH 密码，点击右上角“卸载”。也可从安装完成页点击“卸载”。
2. 核对确认框里的账号、服务器和程序目录。点击“取消”或按 Esc 可退出。确认后会中断正在执行的任务，移除本实例的服务容器、专用网络、程序目录及其中的 HTTPS 证书、私钥和网页口令。工作目录、其下的独立 `skills` 目录、Docker 镜像和 Windows 本机配置保留。
3. **默认保留审计数据和 CodeAgent 登录信息**。在同一服务器上重装会沿用原数据卷。直连模式会生成新网页口令，请妥善保存。若勾选“同时删除审计记录和 CodeAgent 登录信息”并确认，两个数据卷中的上传源码、任务、报告和服务器登录凭据会一并删除，无法恢复。

安装器会在确认前后核对目标。发现陌生文件、资源归属不符或共享数据卷时会停止。旧版安装若已停止且缺少数据卷归属记录，请保留数据，或在原安装目录恢复原服务后再确认卸载。手动部署的实例可能缺少安装标记，安装器不会猜测目录并删除。

## 监听地址怎么选

| 选择 | 安装后如何访问 |
| --- | --- |
| `127.0.0.1`（默认） | 自动建立 SSH 隧道。浏览器访问 Windows 本机地址，本地端口已占用时自动另选。保留安装器窗口，退出后隧道断开。重新打开安装器，使用相同的服务器、目录、监听设置与端口即可重新连接。 |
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

## SmartScreen 和企业签名

GitHub 提供的 ZIP 中的 EXE 未签名。Microsoft Defender SmartScreen 会根据文件和发布者信誉等信息决定是否提示“Windows 已保护你的电脑”。校验 SHA-256 可以确认文件一致性，Windows 的发布者身份校验还需要可信签名。请按企业软件分发流程核实来源，无需关闭系统防护。

发布人员可在有 Windows SDK 的受信任签名机上使用 [sign-release.ps1](https://github.com/f27691734/sec_agent/blob/main/installer/sign-release.ps1)。先在源码目录 installer 中构建，或将已核对摘要的 EXE 放到脚本旁边。通过 Windows 证书存储使用企业批准的代码签名证书，私钥留在签名机上。脚本使用当前用户的个人证书存储和 PATH 中的 SignTool。将下列值换成公司证书指纹和企业批准的 RFC 3161 时间戳服务地址。

```powershell
.\sign-release.ps1 -Thumbprint '替换为40位证书指纹' -TimestampUrl 'https://timestamp.example.org'
```

脚本在 signed 子目录对副本做 SHA-256 签名和时间戳，验签并确认签名者后才打包和生成新的 SHA256SUMS。正式分发使用这份新包和对应摘要。即使签名有效，SmartScreen 也可能根据新文件的信誉和企业策略提示。

## 源码构建与测试

使用 Go 1.26.12 或兼容版本，在 `installer` 目录运行 `build.bat`。首次构建需要下载 go.sum 锁定的模块。Linux 交叉编译命令如下。

```bash
go mod verify
go generate .
go test ./...
go vet ./...
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -tags production,wv2runtime.error -trimpath -buildvcs=false -ldflags '-s -w -H=windowsgui' -o SecAgent-Setup.exe .
```

在 Linux 上执行 `go build -o /tmp/secagent-installer .` 后，可用 `CHROMIUM_BIN=/usr/bin/chromium python ../tests/installer_browser.py /tmp/secagent-installer` 运行模拟浏览器测试。将 WAILS_RUNTIME 设置为 Wails v2.17.4 模块的 internal/frontend/runtime 目录，还会加载生产版 JS 并模拟原生消息接口，检查窗口操作。Docker 集成测试默认跳过。只在一次性测试主机上显式设置 `SEC_AGENT_SYNTHETIC_DOCKER_SAVE` 指向含模拟 CLI 的个人版 docker save 文件方可运行。该测试会发布 19351 端口，并保留 Docker 镜像和测试卷。

在一次性 Linux 测试环境中，将 `SECLENS_TEST_IMAGE` 设为已导入的模拟发行镜像引用，运行 `go test -v -run '^TestDockerRemoval$' -count=1 .` 验证保留数据卸载、重装和彻底卸载。测试使用独立实例名和 19353 端口。Windows 上运行 `go test -run TestWindowsDPAPIRoundTrip .` 验证当前用户加解密和指纹绑定。
