# SecLens Windows 安装器 1.0.4 内网适配说明

**交给 CodeAgent 的任务**　将随附的 `seclens-1.0.4.patch` 合入内网版本。保留原来的 Harbor、域控登录、SSH、端口、目录和部署约定。安装器界面只保留安装与卸载，支持配置回填和可选记住 SSH 密码。先比较内网部署结构，再决定直接应用补丁还是按文件合并。在独立测试实例完成验收，交付内网 EXE、校验值和测试报告。

**范围**　本次变更限于 Windows 安装器、它内嵌的安装和卸载脚本，以及配套测试、文档。无需改动 `backend/`、`frontend/`、`ca_bridge/`、`skills/`、Python Director、审计流程或数据库结构。不要在现有业务实例上试卸载。

| 项目 | 内容 |
| --- | --- |
| 基线 | `c2dd6e04e000588beb74dce933212932905e8553` |
| 目标 | [`cb78acde069121322bd0824686119bcd1052fe1b`](https://github.com/f27691734/sec_agent/commit/cb78acde069121322bd0824686119bcd1052fe1b) |
| 原提交 | 24 个文件，新增 10 个，修改 14 个，新增 1174 行，删除 106 行 |
| 随附补丁 | [seclens-1.0.4.patch](seclens-1.0.4.patch)，20 个源码、测试和文档文件，78,205 字节 |
| 补丁 SHA-256 | `2cc61c03d5382ea1ee98f1c38e955f045668bcf65afc160699418cd81f45fce0` |
| 桌面技术栈 | Go、Wails v2、WebView2、HTML、CSS、JavaScript |
| 预览（可选外链） | [安装首页](https://github.com/f27691734/sec_agent/blob/cb78acd/installer/preview.png) · [卸载确认](https://github.com/f27691734/sec_agent/blob/cb78acd/installer/uninstall.png) |

补丁含左侧插画 `installer/ui/layers.svg`。原提交中的两个预览 PNG、发行 ZIP 和配套摘要不随补丁分发。内网应从合并后的源码重建发行包。应用补丁无需访问 GitHub，构建时需有对应的 Go 工具链及依赖。

## 1. 接收与合并

解压后把本说明和补丁放在一起。以下示例假定内网项目根目录为 `D:\secagent`，交接文件位于 `D:\handoff`。按实际路径调整。先查看本地修改，保留尚未提交的工作。

### Windows PowerShell

```powershell
Set-Location 'D:\secagent'
$patch = 'D:\handoff\seclens-1.0.4.patch'
$expected = '2cc61c03d5382ea1ee98f1c38e955f045668bcf65afc160699418cd81f45fce0'
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $patch).Hash -ne $expected) {
    throw '补丁校验失败，请重新解压原始文件。'
}
git status --short
git apply --stat "$patch"
git apply --check --whitespace=error-all "$patch"
```

**检查通过且尚未合入时**，在同一个 PowerShell 窗口运行以下命令。`git apply` 会修改工作区，保留未暂存状态，便于检查内网差异。

```powershell
git apply --check --whitespace=error-all "$patch"
if ($LASTEXITCODE -eq 0) {
    git apply --whitespace=error-all "$patch"
    if ($LASTEXITCODE -ne 0) { throw '补丁应用失败，请检查工作区。' }
    git status --short
    git diff --check
} else {
    Write-Output '先判断是否已合入或存在内网差异，参见下文。'
}
```

**检查失败时**，运行 `git apply --reverse --check "$patch"`。这条命令只检查能否反向应用，不更改文件。

- 反向检查通过，通常说明改动已经存在。核对具体差异，跳过重复应用。
- 正反向检查都失败，或内网已经部分合入时，按第 3、5 节逐个文件合并。优先保留内网已有的镜像、目录、挂载及实例设置。不要强制覆盖整个 `installer/`。
- 新文件默认处于未跟踪状态。核对 `git status --short` 及第 3 节清单，防止漏带新增的 Go 文件、SVG 和脚本。
- 若内网目录没有 Git 元数据，先在副本根目录用 Git for Windows 运行 `git apply --check`。无版本记录时，先保留可回退的副本，再按文件核对改动。

如需从带完整历史的仓库重新导出同一范围的补丁，在仓库根目录执行以下命令。使用 Git 自带的 `--output` 避免 PowerShell 重定向改变编码。

```bash
git diff --binary --output=seclens-1.0.4.patch c2dd6e0 cb78acd -- installer tests/installer_browser.py ":(exclude)installer/dist/*" ":(exclude)installer/*.png"
```

## 2. 用户能看到的变化

### 安装与回填

- 首页使用横向双栏布局，左侧为 SecLens 标识和内置三层插画，右侧为连接表单。灰色细边、圆角、无系统标题栏。监听 IP 和服务端口收在“高级设置”，支持 `127.0.0.1`、指定网卡、`0.0.0.0`。
- 继续支持服务器检测 Harbor、在线拉取、上传本地 Docker 镜像包和安装后返回访问地址。回环监听使用 SSH 隧道，内网直连使用 HTTPS。
- 自动回填上次有效的服务器 IP、SSH 端口、账号、工作目录、监听 IP、服务端口和镜像地址。本地镜像包需重新选择。配置位于 `%LOCALAPPDATA%\SecLens\config.json`，与 EXE 分离。
- “记住密码”默认关闭。用户主动勾选且 SSH 认证成功后，用当前 Windows 用户的 DPAPI 加密保存。密文与服务器 IP、SSH 端口、账号和已核实的主机指纹绑定。再次打开只显示“已保存”，不向页面回传明文或密文。
- 更换有效的 SSH 目标或账号后不复用旧凭据。主机指纹变化时阻止旧凭据认证。取消勾选清除本地 SSH 密码。网页口令和 CodeAgent 域控凭据不写入该配置。

### 卸载行为

首页或安装完成页右上角均有“卸载”。弹窗显示账号、服务器和程序目录。每次打开时清除数据选项都默认关闭。确认后会中断运行中的任务，执行前应确认目标及任务状态。

| 资源 | 默认卸载 | 勾选同时删除数据 |
| --- | --- | --- |
| 本实例 Web、CLI 容器 | 移除 | 移除 |
| 确认归属的专用网络 | 移除 | 移除 |
| 程序子目录及 HTTPS 证书、私钥和网页口令 | 移除 | 移除 |
| 审计数据库、上传源码、任务与历史报告 | 保留数据卷 | 删除私有数据卷 |
| CodeAgent 登录信息 | 保留登录卷 | 删除私有登录卷 |
| Docker 镜像、工作目录、外置 `skills/` | 保留 | 保留 |
| Windows 配置及用户选择保留的 SSH 密码 | 保留 | 保留 |

默认卸载后，在同一服务器以相同实例名重装可以复用两个数据卷。直连模式重新生成网页口令。**删除服务器登录卷与清除本机 SSH 密码是两个独立操作。** 如需清除本机密码，请在安装器中取消勾选“记住密码”。

## 3. 逐文件改动清单

以下前 20 项均在补丁内。标注“新增”的文件需随内网代码一并纳入版本管理。

| 文件 | 类型 | 改动与合并重点 |
| --- | --- | --- |
| `installer/main.go` | 修改 | 注册本地 API 与插画资源，加载配置，控制连接、可安装状态和卸载状态。保留完成页的 SSH 连接供卸载复用。 |
| `installer/desktop_windows.go` | 修改 | 默认窗口 1060 × 732，保留灰边和原生圆角。正在卸载时关闭窗口会提示可能清理不完整。 |
| `installer/uninstall.go` | 新增 | 内嵌远端脚本。负责预检、五分钟一次性凭证、确认、错误码映射和连接清理。 |
| `installer/profile.go` | 新增 | 配置校验、互斥读写、临时文件替换、SSH 目标绑定、保存和遗忘密码。页面只获得允许展示的字段。 |
| `installer/profile_windows.go` | 新增 | 定位当前用户配置目录，调用 Windows DPAPI 加解密，释放并清理临时内存。 |
| `installer/profile_preview.go` | 新增 | 非 Windows 预览实现，禁用真实密码和配置持久化。 |
| `installer/go.mod` | 修改 | 将 `golang.org/x/sys` 提升为直接依赖，使用 Windows 原生加密接口。 |
| `installer/windows.json` | 修改 | 更新产品版本 1.0.4 和文件版本 1.0.4.0，保留兼容的 EXE 文件名。 |
| `installer/setup.sh` | 修改 | 服务启动及状态检查成功后写入 `installer.resources`，记录专用网络 ID 和两个卷的名称、创建时间及实例标签。 |
| `installer/uninstall.sh` | 新增 | 检查目录、文件清单、容器、镜像、挂载、网络、数据卷和资源共享情况。确认后按顺序移除受管资源。 |
| `installer/ui/index.html` | 修改 | 新布局、记住密码、高级设置、卸载入口、确认弹窗和完成页。 |
| `installer/ui/style.css` | 修改 | 双栏、灰色边框、圆角、卡片、弹窗背景模糊、动效与小窗口适配。 |
| `installer/ui/app.js` | 修改 | 自动保存与回填、密码占位、SSH 指纹确认、卸载预览与取消、清除数据告警、结果展示。 |
| `installer/ui/layers.svg` | 新增 | 左侧三层立体插画及品牌图形。通过本地资源加载，无需外网。 |
| `installer/profile_test.go` | 新增 | 配置重开、敏感字段隔离、目标变化和取消保存测试。 |
| `installer/profile_windows_test.go` | 新增 | Windows DPAPI 加密、重开解密和修改指纹后拒绝解密测试。 |
| `installer/uninstall_test.go` | 新增 | 预检不可清除数据、无效或过期确认凭证、符号链接及陌生文件保护测试。 |
| `installer/docker_test.go` | 修改 | 新增 `TestDockerRemoval`，覆盖独立实例、旧版无记录、目标变化、保留数据重装和停止后清除数据。 |
| `tests/installer_browser.py` | 修改 | 模拟浏览器及 Wails 消息接口，测试窗口按钮、镜像来源、回填、卸载取消和两种确认路径。 |
| `installer/README.md` | 修改 | 安装、连接、回填、卸载、构建和测试说明。 |

原提交另含以下 4 个文件。内网可按自身版本更新预览和发行物。

| 文件 | 类型 | 处理方式 |
| --- | --- | --- |
| `installer/preview.png` | 修改 | 安装主界面预览，可按内网版重新截图。 |
| `installer/uninstall.png` | 新增 | 卸载确认预览，可按内网版重新截图。 |
| `installer/dist/SecAgent-Setup-windows-x64.zip` | 修改 | 使用内网最终源码编译并重新打包。 |
| `installer/dist/SHA256SUMS` | 修改 | 以最终 ZIP 文件的 SHA-256 为准。 |

## 4. 卸载流程与接口

`setup.sh` 和 `uninstall.sh` 由 Go Embed 编入 EXE，经已核实的 SSH 连接运行。脚本依赖安装器传入的变量，不能单独在服务器上执行。所有下列接口均是桌面程序内部 POST 接口，沿用原有会话保护，无需在 Python 服务中新增路由。

```mermaid
flowchart TD
  A[首页点击卸载] --> B[连接 SSH 并核验主机]
  C[安装完成页点击卸载] --> D[复用当前 SSH 连接]
  B --> E[只读预检并记录资源身份]
  D --> E
  E --> F{归属可确认且无共享冲突}
  F -->|否| X[停止并展示原因]
  F -->|是| G[发放一次性凭证并显示确认框]
  G -->|取消或 Esc| H[销毁凭证]
  G -->|确认| I{凭证有效且资源复核通过}
  I -->|否| X
  I -->|是| J[移除容器和专用网络并清理 HTTPS 文件]
  J --> K{明确选择删除数据}
  K -->|否| L[保留私有卷]
  K -->|是| M[复核后删除私有卷]
  L --> N[清理程序子目录并关闭 SSH]
  M --> N
  N --> O[显示卸载结果]
```

| 接口 | 调用方式与关键字段 |
| --- | --- |
| `/api/preferences` | 获取 `server`、`image`、`saved`、`canRemember`。禁止返回保存的密码或加密数据。 |
| `/api/save` | 保存有效配置与镜像地址。`forget=true` 时同时遗忘密码，不传 SSH 明文。 |
| `/api/connect` | 已有接口增加 `remember`、`saved`、`uninstall`。首页卸载使用 `uninstall=true`，首次连接按已有流程核对 SSH 指纹。 |
| `/api/prepare-uninstall` | 安装完成页使用当前连接进行预检，成功返回一次性凭证、账号与目录。 |
| `/api/cancel-uninstall` | 销毁凭证。仅为此次卸载建立的连接随之关闭，完成页原连接可保留。 |
| `/api/uninstall` | 只接收 `ticket` 和 `purge`。目标来自当前连接和预检查记录，不接收前端重新指定的目录、命令或容器名。 |

预检成功时的示例响应如下。

```json
{
  "ticket": "<一次性随机值>",
  "peer": "root@192.0.2.20",
  "path": "/opt/sec-agent/sec-agent-codeagent"
}
```

默认确认请求和成功响应分别如下。

```json
{"ticket":"<预检返回值>","purge":false}
```

```json
{"removed":true,"purged":false}
```

确认凭证与当前 SSH 连接及预检记录关联，有效期 5 分钟。提交时先消费凭证，再复核资源。目录设备号与 inode、镜像 ID、容器 ID、网络 ID、卷标识中的任一项变化都可能使检查失败。失败后需重新预检。远程删除分步执行，中途出错可能已移除部分资源，`partial` 必须显示“卸载未完成”，不能报成功。

## 5. CodeAgent 内网适配顺序

### 5.1 先核对部署结构

将内网 `deploy/codeagent/run.sh`、实际发行包里的 `run.sh`、`installer/install.go` 和两个内嵌脚本放在一起核对。前两个部署文件及 `installer/install.go` 在本次提交中均未修改。优先检查内网是否存在额外的实例前缀、共享挂载、蓝绿环境或自定义登录目录。

| 核对项 | GitHub 个人版默认值 |
| --- | --- |
| 实例与标签 | `secagent-ca`，`secagent.ca.instance=secagent-ca` |
| Web / CLI 容器 | `secagent-ca-web`、`secagent-ca-cli` |
| 专用网络 | `secagent-ca-net` |
| 审计数据卷 / 登录卷 | `secagent-ca-data`、`secagent-ca-login` |
| Web 挂载 | 程序目录 `app/` → `/app`，数据卷 → `/data` |
| CLI 挂载 | 程序目录 `cli/` → `/bridge`，登录卷 → `/home/runner/.cac` |
| HTTPS 挂载 | 程序目录 `access/` → Web `/access`，仅直连模式 |
| 镜像标题标签 | `org.opencontainers.image.title=Sec Agent` |
| 容器用户 | `10001:10001` |

**蓝绿环境。** 公开版使用固定实例名，没有自动识别蓝绿部署。若内网变更了实例名，需要让安装预检、安装、资源记录及卸载指向同一个实例。逐一核实标签、容器 ID、挂载源路径和镜像 ID。不得按公共前缀批量删除。另一套实例的容器、网络、目录与卷应在验收前后保持不变。

**登录目录。** 公开版个人安装使用 Docker 命名登录卷。若内网使用 `login/.cac`、`login-2/.cac` 等宿主机目录挂载，当前脚本可能返回 `conflict`，安装端记录固定卷名也可能失败。需同时适配安装记录和卸载检查，区分 `volume` 与 `bind`。保留外部挂载及共享凭据，无法确认私有归属时停止。实际保留了登录目录时，完成页也要如实说明，不能提示凭据已删除。

### 5.2 核对程序目录和资源记录

```text
<工作目录>/
├── skills/                         用户独立维护，保留
└── sec-agent-codeagent/            受管程序子目录
    ├── app/
    ├── cli/
    ├── access/                     仅 HTTPS 直连模式
    ├── SHA256SUMS
    ├── README.md
    ├── run.sh
    ├── manage.sh
    ├── revision.txt
    ├── login-hosts.txt
    ├── image.id
    ├── installer.info
    ├── installer.resources         1.0.4 安装成功后写入
    └── install.log
```

- `installer/setup.sh` 在 `manage.sh up` 和 `status` 成功后记录网络 ID、卷名、卷创建时间及标签。`manage.sh stop` 会移除容器，后续可用记录核验已分离的卷。
- 旧版没有 `installer.resources` 时，仍有容器可通过实际挂载验证。若容器已移除、卷已分离且没有匹配记录，清除数据请求应被拒绝。可保留数据卸载，或先恢复原实例再操作。无法确认归属的分离网络保留。
- `installer/uninstall.sh` 校验安装标记和固定子目录，拒绝路径不符、额外挂载、陌生文件等情况。对 `app/`、`cli/` 会比对 `SHA256SUMS` 中的文件路径。该检查不能证明同名文件内容未经修改。内网若允许用户直接维护包内配置，先迁出或备份。
- 对内网新增的 `config/`、`logs/`、`.env`、`skills/` 等内容，区分发行文件、安装器生成文件、用户配置和业务数据。只清理能确认归属的内容，保留陌生文件检查。不要删除整个工作目录。
- 默认卸载移除程序后，若需再清除遗留数据卷，安装目录本身已不存在。不要仅凭同名卷强制清除，应在确认同一实例并恢复受管安装后，再走明确的清除流程。

### 5.3 核对镜像和 HTTPS 权限

- 产品显示名为 SecLens，当前镜像标题仍是 `Sec Agent`。若内网改过镜像标签，核对 `installer/install.go` 的镜像检查以及 `installer/uninstall.sh` 的 HTTPS 清理检查，兼顾旧版镜像。不要取消镜像校验。
- `access/` 中受管文件仅有 `key.pem`、`cert.pem`、`password`。SSH 账号无法直接清理时，脚本使用已确认的本地原发行镜像、禁用网络、只读容器根文件系统和受限权限，以容器 UID 10001 核查后清理。Rootless Docker 会映射宿主机 UID，应在容器内核实。内网变更容器用户时需同步检查。
- 保留 SSH 主机验证、安装器会话保护、一次性凭证和默认不清除数据的行为。所有删除确认都须复核实例资源归属。

### 5.4 再合并安装器代码

1. 合并 `profile*.go` 与 `go.mod`，核实当前 Windows 用户加密与遗忘密码行为。
2. 合并 `uninstall.go`、`uninstall.sh`、`setup.sh`，按上述核对结果处理内网差异。
3. 合并 `main.go`、`desktop_windows.go`、`windows.json`，保留内网现有安装、拉取与登录配置。
4. 合并 `installer/ui/` 和对应测试，确保 SVG、脚本、页面资源一起编入 EXE。
5. 在独立测试环境验收，再构建内网发行包。正常流程不需要重新打包业务镜像，除非内网镜像自身与安装契约存在差异。

## 6. 测试、构建和交付

### 6.1 已有证据与待验证项

公开版此前已通过 Linux Go 单元测试、竞态检测、静态检查、模拟 Wails 浏览器测试和独立 Docker 实例的保留数据卸载、重装、停止后清除数据测试。Windows x64 EXE 和测试程序已交叉编译。**原生 Windows DPAPI、内网域控、内部镜像、内网蓝绿隔离及外部目录挂载仍需在目标环境验证。** 下列清单是验收要求，不代表全部已在内网通过。

### 6.2 Windows 构建与测试

使用 Go 1.26.12 或兼容工具链及项目锁定的依赖。Windows 桌面运行需 WebView2。在 PowerShell 中从内网项目进入 `installer` 目录，逐条执行，遇到失败先定位原因。`TestWindowsDPAPIRoundTrip` 须在 Windows 当前用户下运行，确认日志中实际执行了该用例。

```powershell
Set-Location 'D:\secagent\installer'
go mod verify
go generate .
go test -v -count=1 -run '^TestWindowsDPAPIRoundTrip$' .
go test -count=1 ./...
go vet ./...
.\build.bat
Get-FileHash -Algorithm SHA256 -LiteralPath .\SecAgent-Setup.exe
```

### 6.3 隔离的 Linux 测试

从 `installer/` 执行。仅在一次性测试环境使用与内网发行结构一致、含模拟 CLI 的镜像。先确认 19353 端口空闲。替换镜像引用，并确保未设置旧集成测试的 `SEC_AGENT_SYNTHETIC_DOCKER_SAVE` 环境变量。`TestDockerRemoval` 通过替换默认实例前缀隔离测试资源。若内网修改了前缀或资源生成方式，应先同步修改测试隔离逻辑，再运行并确认最终结果为 `PASS` 且没有跳过。

```bash
go test -count=1 ./...
go test -race ./...
go vet ./...
SECLENS_TEST_IMAGE='registry.example.org/qa/seclens:fixture' go test -v -run '^TestDockerRemoval$' -count=1 -timeout 10m .
```

页面测试需要 Playwright、Chromium 及可用的 Go 模块缓存。设置 `WAILS_RUNTIME` 后会额外加载生产版 Wails JavaScript，模拟原生窗口消息。

```bash
preview_dir=$(mktemp -d)
go build -o "$preview_dir/installer" .
export WAILS_RUNTIME="$(go list -m -f '{{.Dir}}' github.com/wailsapp/wails/v2)/internal/frontend/runtime"
CHROMIUM_BIN=/usr/bin/chromium python3 ../tests/installer_browser.py "$preview_dir/installer"
```

### 6.4 验收清单

| 编号 | 操作 | 预期结果 |
| --- | --- | --- |
| 01 | 首次打开安装器 | 默认配置正确，显示插画和安装、卸载入口 |
| 02 | 填写有效配置后关闭重开 | 正确回填，离线文件需重新选择 |
| 03 | 不勾选记住密码 | 本地不保存 SSH 密码 |
| 04 | 勾选并成功登录后重开 | 可复用加密凭据，密码框不显示原文 |
| 05 | 取消勾选记住密码 | 清除已保存的凭据 |
| 06 | 改变服务器、SSH 端口或账号 | 不复用旧密码 |
| 07 | 测试机主机指纹变化 | 旧凭据认证被阻止 |
| 08 | Harbor 可达 | 在线拉取、安装、返回访问地址 |
| 09 | Harbor 不可达 | 可切换为本地 Docker 镜像上传并完成安装 |
| 10 | 勾选清除后取消或按 Esc | 服务与数据不变，重开弹窗默认不勾选 |
| 11 | 默认卸载 | 程序、受管容器及专用网络移除，保留两个私有卷 |
| 12 | 以同一实例重装 | 两个卷中预置的测试数据均可读回 |
| 13 | 明确勾选清除数据后卸载 | 经确认的两个私有卷删除，镜像、外部目录和无关文件保留 |
| 14 | 通过 `manage.sh stop` 停止后再卸载 | 按归属记录核验分离资源 |
| 15 | 旧版本无资源记录 | 有容器时检查实际挂载，无归属证据时拒绝删卷 |
| 16 | 其他容器共享数据卷或专用网络 | 拒绝删除受共享影响的资源 |
| 17 | 程序目录含陌生文件或路径指向符号链接 | 阻止删除并提示核对 |
| 18 | 凭证过期、重放或无效 | 拒绝执行，重新预检 |
| 19 | 确认前后目标容器等资源发生变化 | 拒绝执行，提示目标变化 |
| 20 | 两个隔离测试实例模拟蓝绿部署 | 仅处理目标实例，另一实例容器、卷、目录和访问均不受影响 |

### 6.5 发行物与回报

Windows 构建输出为 `installer/SecAgent-Setup.exe`。将最终 EXE、`README.md` 和 `THIRD_PARTY_NOTICES.txt` 打包到 `installer/dist/SecAgent-Setup-windows-x64.zip`，重新计算 ZIP 的 SHA-256 并更新 `installer/dist/SHA256SUMS`。如有企业签名流程，先签名和验签，再打包计算摘要。不要打包个人配置、SSH 密码、HTTPS 私钥、登录目录或真实业务数据。

交付时请列出实际修改文件、内网与公开版的差异、每项测试结果、未验证项及原因、安装包路径和校验值。若某类外部登录目录必须保留，请明确写入卸载提示和验收报告。
