# Sec Agent · CodeAgent 文本规范审查

此包安装在 Linux amd64 的 Docker 主机上，配合已经导入的企业基础镜像使用。Python 3.12 依赖、前端和固定版本的 Cloudflare 规划组件随包提供。无需在线安装、构建镜像或 Compose。包内不含内网镜像、登录文件或密钥。

## 首次部署

先用已登录的专用目录。宿主机目录须归 UID 10001 所有，权限 700，容器内路径为 `/home/runner/.cac`。该目录会持久保存 CLI 会话及日志，须按内网源码的保密要求管理。不要与另一个运行中的客户端共用同一目录。

在解压后的目录中执行，替换第一行的路径。如果本机镜像标签不同，设置 `R0_IMAGE` 为本地的完整标签。

```bash
export R0_CAC_DIR=/srv/sec-agent/login/.cac
export R0_IMAGE=sn0w1e/agent-base:py312-ca1.2615.02.05-r1
bash run.sh check
bash run.sh smoke
bash run.sh up
bash run.sh verify
```

1. `check` 断网核对 SHA256SUMS、基础镜像、Python、Node、规划器、登录目录权限、CLI 版本和参数。这个步骤不能证明登录尚未过期。
2. `smoke` 使用登录态向模型发一次固定的 JSON 回显请求。预期输出 `"ok": true`。已经启动服务时直接用 `verify`。
3. `up` 会先做离线检查。启动后 Web 仅监听宿主机 `127.0.0.1:8089`，可通过内网已有的认证代理访问。桥接端口 8091 不发布到宿主机。健康状态表示 CLI 环境和桥接已就绪，模型以本次初始化事件为准。
4. `verify` 自动上传一个只有平方函数的合成 ZIP，检查任务完成、调用回执和 JSON 下载。预期为 `completed` 且有 `calls`。如模型判断异常请通过审计记录查看合成任务。该检查会调用真实模型，不能用于推断产品准确率。

## 启用 sn0w1e 企业规范自查

本次更新的离线包包含两种模式。默认保留 `controls`。如需逐行检查十条企业规范，在首次部署或按下文升级时，先在同一个终端执行以下命令，再执行 `check`、`up`、`verify`。原有运行中的容器需按维护流程重建才会读取新配置。

```bash
export AUDIT_WORKFLOW_MODE=standards
export AUDIT_STANDARDS_MAX_BLOCKS=12
export AUDIT_STANDARDS_TIMEOUT_SECONDS=900
```

`standards` 使用随包固定的 sn0w1e 规范和行段校验脚本。每段最多 400 行，包含配置、测试与注释，每段核对十条规范。此模式不加载额外的 `AUDIT_CONTROLS_FILE`。常见敏感值会被遮蔽，规则无法识别所有格式，请只提交获准送往内网模型的内容。模型发现规范偏差或证据不足时，后端用新会话复核。报告的 `skill.mode` 为 `standards`。`verify` 会检查样例是否有效返回 10 项判定。

默认检查 12 个行段，时限 900 秒。可按容量将上限调整到 1 至 1000 个行段、1 至 86400 秒。超出预算的行段、非文本或无法读取的文件均计入缺口。报告 `standards.complete` 表示覆盖及复核记录完整，仍需检查偏差和证据不足项。

## 本地 Skill 目录

在解压目录运行 `bash run.sh skills-dir`，命令会创建预留目录并输出绝对路径，无需 Docker 或登录。默认目录与 `sec-agent-codeagent/` 同级。例如，在 `/srv/sec-agent/sec-agent-codeagent/` 执行时，目录为 `/srv/sec-agent/skills/`。

`check` 和 `up` 也会尝试创建并显示此目录。首次创建时仅当前用户可访问，已有目录的权限和内容保持不变。创建失败时，原有文本审查仍可启动。可在启动前设置 `SEC_AGENT_SKILLS_DIR` 为其他绝对路径。升级时保持同一父目录或相同的环境变量即可。

目录内容由你管理。部署脚本不会把它打入离线包、挂载进容器或随服务停止而清理。放入文件不会自动切换当前工作流。

## 配置和维护

- 默认实例名 `secagent-ca`，可提前设置 `SEC_AGENT_INSTANCE`、`SEC_AGENT_PORT`。镜像需要 Python 3.12、Git、Node 22+ 和完整的 `/home/runner/codeagentcli/codeagent` 包装器。文档对应 CLI 版本为 1.2615.02.05。若模型只能经特定 Docker 网络访问，设 `R0_NETWORK` 为已存在的网络名。
- 如需补充规范，启动前设置 `AUDIT_CONTROLS_FILE` 为宿主机绝对文件路径，确保 UID 10001 可以读取。格式参考 `app/knowledge/controls.json`，新增编号不得与内置规范重复。上传包中的配置无权覆盖规范。
- `bash run.sh status` 查看实例状态。升级前等任务结束，先在原目录执行 `bash run.sh stop`，再在新目录运行 `up`。停止会移除本实例的两个容器，保留数据库卷、内部网络和登录目录。正在执行的任务不会自动恢复。
- `up` 每次自动生成同一对容器使用的随机桥接密钥。也可以提供 `AUDIT_CODEAGENT_KEY`，至少 32 个可打印 ASCII 字符。这是容器间鉴权密钥，不能替代 CodeAgent 登录。桥接进程启动 CLI 时不会转发该密钥。
- 仅向可信运维人员开放 Docker 权限。排查时可查看 `docker logs --tail 60 secagent-ca-cli` 和 `docker logs --tail 60 secagent-ca-web`。不要外发 .cac、容器环境变量、源码或原始模型会话。数据库报告保留 7 天，登录目录由客户端独立维护。

## 看板与人工确认

升级时沿用原数据库卷。新版本会自动补算库内仍有最终报告的任务，已清理的任务无法恢复。看板累计已完成和部分覆盖任务的已审文件数、物理行数、发现问题数和人工确认数。不同任务复扫分别计数，物理行包含空行和注释。旧报告未记录的行数不参与累计，页面会注明缺失范围。

打开报告，展开问题后可点击“确认为问题”或“撤销确认”。看板及下载的报告会同步更新。报告保留 7 天，过期后只保留任务 ID 和统计数字，无法再修改确认结果。审计记录列表最多显示 30 条，看板累计不受此限制。

## 实际范围

Web 使用 Python 后端、SQLite 和单任务队列。只有 Web 容器接收归档并做 Cloudflare 文件规划。桥接容器仅接收已选规范、文本片段和输出格式，无上传卷。CLI 禁用工具、外部 MCP、斜杠命令和自动更新。模型由登录客户端选定。CodeAgent 不执行原生 Skill 或 Six-phase Audit。报告的 `runtime` 为 `codeagent`，默认 `controls` 模式下 `skill.mode` 为 `planner-only`。

单次输入最多 63,000 UTF-8 字节，终态正文最多 16,000 字符。每个单元最多 600 秒，默认 480 秒无可见正文即停止，可通过 `REVIEW_IDLE_SECONDS` 在 5 至 600 秒内调整。缺少 JSON 对象或 checks 数组时，在原单元时间内使用同一会话纠正一次。单元之间开启新会话。未报告的 token 用量为 null。会话 UUID 只用于桥接内部校验。

默认 `controls` 模式沿用本项目规范工作流的每任务 12 单元、15 分钟和每单元源码 48,000 字节预算。已返回的单元可下载阶段性报告，超出预算的内容计入覆盖缺口。该包适合先验证内网连接和小范围规范检查，不覆盖几万文件的完整项目。

## 常见故障

| 提示 | 检查项 |
| --- | --- |
| cac_mount_missing / cac_permissions_invalid / cac_empty_or_inaccessible | 专用登录目录路径、属主、700 权限和已有登录状态 |
| cli_unavailable / required_flags_missing | 核对镜像版本及原始 CLI 包装器的帮助输出 |
| bridge_unavailable / bridge_auth_required | 查看桥接容器状态、内部网络和两侧共享密钥 |
| auth_error / certificate_error | 登录是否有效、企业 CA 和包装器是否完整 |
| tool_policy / session_mismatch | 检查 init 工具列表是否为空、同次调用的 UUID 是否一致 |
| no_progress / deadline | 分别代表无正文进展超时、单次总时限耗尽 |
| contract_json / contract_checks | 模型结果未满足 JSON 或规范字段要求 |
| codeagent_busy | 单桥接仅允许一个运行中的请求 |
| prompt_limit / bridge_answer_limit | 输入字节或输出字符超出阈值 |

该桥接使用项目内的 `controls-v1` 契约。交接文档未附其他系统的完整 HTTP 请求和响应定义，请使用本包配套的两端。
