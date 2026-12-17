# Sec Agent 离线部署

适用于已导入 Linux amd64、Python 3.12 基础镜像的 Docker 主机。离线包包含 Web 前端、后端和 Python 依赖。沿用旧版的目录、实例名和数据卷。六阶段审计只登记任务和接收报告，威胁建模支持草稿编辑和确认。服务无需 CLI 登录。

## 首次部署

请使用 `tar -xzpf 离线包文件名.tar.gz` 保留应用文件的读取权限，再进入解压目录执行以下命令。若使用其他已导入镜像，请先将 `R0_IMAGE` 改为本地标签。镜像需要提供 `python`，并允许 UID 10001 运行。

```bash
export R0_IMAGE=sn0w1e/agent-base:py312-ca1.2615.02.05-r1
bash run.sh check
bash run.sh up
bash run.sh verify
```

- `check` 校验 SHA256SUMS、镜像架构、Python、前端和两条业务路径。`smoke` 兼容旧命令，执行同一离线检查。
- `up` 重做检查并启动一个 Web 容器，默认发布到宿主机 http://127.0.0.1:8089 。仅限可信本机使用，远程接入需自行配置鉴权。
- `verify` 上传两个临时示例，检查六阶段待提交状态和威胁模型草稿，随后删除测试记录。
- `status` 查看实例和服务状态。`stop` 移除本实例的 Web 容器，保留数据库卷和本地 Skill 目录。

## 本地 Skill 目录

在解压目录运行 `bash run.sh skills-dir`，命令会创建预留目录并输出绝对路径，无需 Docker 或登录。默认目录与 `sec-agent-codeagent/` 同级。例如，在 `/srv/sec-agent/sec-agent-codeagent/` 执行时，目录为 `/srv/sec-agent/skills/`。

`check` 和 `up` 也会尝试创建并显示此目录。首次创建时仅当前用户可访问，已有目录的权限和内容保持不变。创建失败时，Web 服务仍可启动。可在启动前设置 `SEC_AGENT_SKILLS_DIR` 为其他绝对路径。升级时保持同一父目录或相同的环境变量即可。

目录内容由你管理。部署脚本不会把它打入离线包、挂载进容器或随服务停止而清理。放入文件不会自动切换当前工作流。

## 配置和升级

可设置 `SEC_AGENT_INSTANCE`（默认 `secagent-ca`）、`SEC_AGENT_PORT`（默认 8089）、`AUDIT_RETENTION_DAYS`（默认 7 天，0 表示保留至手动删除）及上传保护参数 `AUDIT_UPLOAD_MIB`、`AUDIT_EXPANDED_MIB`、`AUDIT_FILE_MIB`、`AUDIT_ENTRY_LIMIT`。

升级前先在旧目录用旧脚本执行 `bash run.sh stop`，备份对应数据库卷，默认名为 `secagent-ca-data`。新目录沿用相同实例名执行 `up` 和 `verify`。已导入的六阶段报告可继续查看，旧独立规范审查记录不进入新看板。排查时可运行 `docker logs --tail 60 secagent-ca-web`，请勿公开项目内容或数据库。
