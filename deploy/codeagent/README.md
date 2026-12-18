# Sec Agent 离线部署

适用于已导入 Linux amd64、Python 3.12 基础镜像的 Docker 主机。离线包包含 Web 前端、后端和 Python 依赖。沿用旧版的目录、实例名和数据卷。六阶段审计只登记任务和接收报告，威胁建模支持草稿编辑和确认。这两种模式无需 CLI 登录。启用独立的 CodeAgent 规范审查需要已有的 CLI 登录目录，离线包附带文件规划器和桥接服务。

## CodeAgent 启用条件

- 默认 `SEC_AGENT_CODEAGENT=auto`。在部署父目录下找到 `login/.cac` 且镜像名不以 `python:` 开头时自动启用。用 `on` 强制启用并在缺少依赖时停止部署，`off` 仅启动 Web。通过 Windows 推送时对应 `deploy.local.json` 的 `codeagent` 字段。
- 内网镜像须提供 Python 3.12、Node.js 22+ 和 `/home/runner/codeagentcli/codeagent`。设置 `R0_CAC_DIR` 可指定其他服务器登录目录的绝对路径。目录必须非空、容器内属主 UID 10001、权限 0700。不要将登录目录提交到 Git。
- 仅 CLI 容器挂载登录目录。Web 容器只通过专用网络和启动时随机生成的密钥访问桥接。桥接端口 8091 不发布到宿主机。CLI 经 `R0_NETWORK` 指定的 Docker 网络访问模型，默认为 `bridge`。请确保 CLI 使用受批准的内网模型。
- 可设置 `AUDIT_CONTROLS_FILE` 指向服务器上的附加规范 JSON 文件，格式与 `app/knowledge/controls.json` 相同。以只读方式挂载，规则编号不得重复。预留的本地 Skill 目录仍由用户管理。

## 首次部署

请使用 `tar -xzpf 离线包文件名.tar.gz` 保留应用文件的读取权限，再进入解压目录执行以下命令。若使用其他已导入镜像，请先将 `R0_IMAGE` 改为本地标签。镜像需要提供 `python`，并允许 UID 10001 运行。

```bash
export R0_IMAGE=sn0w1e/agent-base:py312-ca1.2615.02.05-r1
bash run.sh check
bash run.sh up
bash run.sh verify
```

- `check` 离线校验文件摘要、镜像、Web 和业务配置。启用桥接时还会用合成文件实际运行规划器，检查 CLI 版本、参数和登录目录，无需调用模型。
- `smoke` 在启用桥接且服务尚未启动时向模型发送简短测试。已启动服务请改用 `verify-agent`。
- `up` 重做检查并启动 Web 和已启用的 CLI 容器，默认发布到宿主机 http://127.0.0.1:8089 。仅限可信本机使用，远程接入需自行配置鉴权。
- `verify` 上传两个临时示例，检查六阶段待提交状态和威胁模型草稿，随后删除测试记录。
- `verify-agent` 上传合成 Python 示例并调用模型，成功时输出 `completed`、模型名和调用统计。结束后删除测试记录。该命令需要可用的内网登录并消耗少量模型额度。
- `status` 查看实例和服务状态。`codeagent.ready` 仅表示桥接可用，模型登录过期等问题需通过实际调用确认。`stop` 移除本实例的 Web 和 CLI 容器，保留数据库卷和登录目录。

## 本地 Skill 目录

在解压目录运行 `bash run.sh skills-dir`，命令会创建预留目录并输出绝对路径，无需 Docker 或登录。默认目录与 `sec-agent-codeagent/` 同级。例如，在 `/srv/sec-agent/sec-agent-codeagent/` 执行时，目录为 `/srv/sec-agent/skills/`。

`check` 和 `up` 也会尝试创建并显示此目录。首次创建时仅当前用户可访问，已有目录的权限和内容保持不变。创建失败时，Web 服务仍可启动。可在启动前设置 `SEC_AGENT_SKILLS_DIR` 为其他绝对路径。升级时保持同一父目录或相同的环境变量即可。

目录内容由你管理。部署脚本不会把它打入离线包、挂载进容器或随服务停止而清理。放入文件不会自动切换当前工作流。

## 配置和升级

可设置 `SEC_AGENT_INSTANCE`（默认 `secagent-ca`）和 `SEC_AGENT_PORT`（默认 8089）。任务默认保留至手动删除。原部署若显式设置了 `AUDIT_RETENTION_DAYS`、`AUDIT_UPLOAD_MIB`、`AUDIT_EXPANDED_MIB`、`AUDIT_FILE_MIB`、`AUDIT_ENTRY_LIMIT`、`AUDIT_REPORT_MIB` 或 `REVIEW_IDLE_SECONDS`，正值仍生效，未设置或 0 表示不设应用配额。

容器继承 Docker 和宿主机资源与日志策略。请确认宿主机的磁盘、内存、inode 和日志轮转配置。应用默认不会因运行时间或单元数量停止文本规范任务。只接受可信项目包，避免压缩包耗尽存储空间。

升级前先在旧目录用旧脚本执行 `bash run.sh stop`，备份对应数据库卷，默认名为 `secagent-ca-data`。新目录沿用相同实例名执行 `up` 和 `verify`。保留期内的六阶段报告和历史 CodeAgent 规范审查报告可继续查看。排查时可运行 `docker logs --tail 60 secagent-ca-web`，请勿公开项目内容或数据库。
