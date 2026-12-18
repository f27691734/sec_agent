# Sec Agent 运行统计与大项目支持合并清单

## 选择合并起点

本清单对照的是 GitHub 仓库中的代码。最终功能提交为 [`4d43890`](https://github.com/f27691734/sec_agent/commit/4d43890ed5b3f3e2b522383ea727b08d36479ed9)，分支为 `feature/task-activity-large-projects`。本页另作一次文档提交，应用无需这份文件即可运行。下方行号固定指向功能提交，即使分支以后继续更新也可核对。

| 你的代码起点 | 选择一组改动 | 运行和打包所需的变动 |
| --- | --- | --- |
| `7531f82`，尚未合入统计 | [两次更新的总差异](https://github.com/f27691734/sec_agent/compare/7531f82...4d43890) | 21 个文件，其中新增 3 个 |
| `4d58ae4`，已经完整合入统计 | [仅本次调整](https://github.com/f27691734/sec_agent/commit/4d43890ed5b3f3e2b522383ea727b08d36479ed9) | 18 个文件，均为修改 |
| 内网自行修改过部分文件 | [原统计更新](https://github.com/f27691734/sec_agent/commit/4d58ae43e74efc68989d0dbe0e386ce38d13338b) 和上面两列对照 | 按模块合并。不要覆盖内网自定义的任务入口和已有桥接逻辑 |

### Windows 手动合并

先备份本地改动。以下命令在 Windows CMD、已关联原仓库的 Git 工作目录执行。只生成并检查补丁，不切换分支、不写入工作区文件。若只是下载的源码目录，可在另一份 Git 克隆中生成补丁，再回本地目录执行检查。

```bat
cd /d D:\secagent
git status --short
git fetch origin feature/task-activity-large-projects
set "BASE=7531f82"
git diff --binary --output=D:\secagent-update.patch %BASE% 4d43890 -- backend ca_bridge frontend/src scripts deploy/codeagent/run.sh
git apply --stat D:\secagent-update.patch
git apply --check D:\secagent-update.patch
```

已完整合入统计时，把上面的 `set "BASE=7531f82"` 换成 `set "BASE=4d58ae4"`。两份补丁二选一。补丁不包含文档、测试、登录目录、`push.bat` 或本机部署设置。

若检查通过且确认差异符合内网实现，执行 `git apply D:\secagent-update.patch`。若检查失败，保留本地改动并按下方文件及行号对照。即使补丁检查通过，也应检查内网自定义代码是否仍引用已删除的常量，尤其是旧版的单元预算、队列上限及单会话状态。若本地只合过部分统计文件，不要整包覆盖。

## 一、运行与打包文件

### 统计模块

| 文件和最终版行号 | 统计更新 4d58ae4 | 配额调整 4d43890 |
| --- | --- | --- |
| [`backend/activity.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/activity.py)<br>[1–230](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/activity.py#L1-L230) | 新增。`summarize` 计算角色、关联数、首末事件和重叠峰值。`parse_summary` 处理脱敏行，`Tracker` 隔离每个任务的活动会话。 | 移除统计文件、别名编号和事件数量的旧上限，保留时间格式、重复检查和角色白名单。 |
| [`ca_bridge/telemetry.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/ca_bridge/telemetry.py)<br>[1–142](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/ca_bridge/telemetry.py#L1-L142) | 新增。按当前 CLI 返回的会话 ID 增量读取对应日志，输出匿名委派和活动记录。 | 移除 1 MiB 跳行和 3 秒缓存。未写完的一行保留到下次读取，父会话的镜像记录去重。 |
| [`frontend/src/AgentActivity.vue`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/AgentActivity.vue)<br>[1–249](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/AgentActivity.vue#L1-L249) | 新增。运行面板、观测跨度、重叠峰值、角色、时间线、委派表、统计补录和清除。 | 取消 262,144 字符输入框上限，支持更大编号。每页显示 100 条，可翻页查看全部记录。 |

### 后端、桥接与报告

| 文件和最终版行号 | 统计更新 4d58ae4 | 配额调整 4d43890 |
| --- | --- | --- |
| [`backend/archive.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/archive.py)<br>[13–38](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/archive.py#L13-L38)、[66–136](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/archive.py#L66-L136)、[145–219](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/archive.py#L145-L219) | — | 去掉默认 1 GiB 上传、4 GiB 展开、32 MiB 单文件、10 万条目、24 层和 240 字节路径段限制。跳过源码包的 `.git`，拒绝危险路径及链接。TAR/TGZ 流式读取。移除默认 128 MiB 报告总量和 5 MiB 单 JSON 上限。显式配额报错分别指出具体字段。 |
| [`backend/main.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/main.py)<br>[24–137](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/main.py#L24-L137)、[160–267](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/main.py#L160-L267)、[297–335](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/main.py#L297-L335)、[362–487](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/main.py#L362-L487)、[558–564](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/main.py#L558-L564) | 迁移 `agent_activity`、`run_started_ms`、`run_elapsed_ms`，保存任务统计和用时。任务详情支持实时读取，新增统计导入、清除接口。 | 移除固定 4 个排队及运行名额和单线程设置，采用 Python 默认线程池。SQLite 开启 WAL 并在进程内串行写入，取消自设的 15 秒锁等待。默认不自动过期。手动登记只检查是否存在文件，移除文件名长度、统计 256 KiB、模型和架构预览 256 KiB 上限。报告先写临时文件，报告 ZIP 直接从文件解析。 |
| [`backend/review.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/review.py)<br>[16–18](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/review.py#L16-L18)、[61–84](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/review.py#L61-L84)、[109–153](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/review.py#L109-L153) | 把当前任务的 `Tracker` 传给文本规范审查客户端。 | 取消 12 单元、48,000 字节、900 秒任务预算、600 秒单元时间预算和非源码路径列表 50 条截断。合并短时间内的中间报告写入，最终报告仍含全部已处理单元。 |
| [`backend/skill.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/skill.py)<br>[17–34](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/skill.py#L17-L34)、[89–105](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/skill.py#L89-L105) | — | 删除适配器的 8 文件、24,000 字节分组参数及 60 秒规划超时，沿用原生分组默认值。取消规范长文本 1,000 字符和信号列表 32 条上限。仅改 Python 适配层，保留快照校验。 |
| [`backend/policy.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/policy.py)<br>[15–28](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/policy.py#L15-L28) | — | 去掉规范判定最多 10 个引用、引用短句最长 160 字符的上限，保留路径、行号和原文匹配。 |
| [`backend/codeagent.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/codeagent.py)<br>[22–25](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/codeagent.py#L22-L25)、[40–53](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/codeagent.py#L40-L53)、[67–93](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/codeagent.py#L67-L93) | 关联请求编号、读取桥接统计，完成后保存快照。 | 去掉默认单次 600 秒、128,000 字节请求体上限及固定长度响应读取。明确传入的正超时仍由服务端执行。 |
| [`ca_bridge/cli.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/ca_bridge/cli.py)<br>[14–16](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/ca_bridge/cli.py#L14-L16)、[100–102](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/ca_bridge/cli.py#L100-L102)、[154–156](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/ca_bridge/cli.py#L154-L156)、[189–244](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/ca_bridge/cli.py#L189-L244) | 只把通过会话校验的编号绑定给当前统计器。 | 移除本地 Prompt、累计输出、单行事件和最终回复长度上限。按行增量解析字节流。任务默认无总时限及无进展时限，保留显式取消和工具策略检查。 |
| [`ca_bridge/server.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/ca_bridge/server.py)<br>[12–14](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/ca_bridge/server.py#L12-L14)、[42–86](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/ca_bridge/server.py#L42-L86)、[96–132](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/ca_bridge/server.py#L96-L132) | 进度查询和终态带回当前会话的匿名统计。 | 移除旧的 63,000 字节 Prompt、128,000 字节请求体和 1 MiB 统计截断。取消默认 600 秒总时限、480 秒无进展时限。按请求编号隔离并发、进度与取消，拒绝重复的活动编号。 |
| [`backend/contracts.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/contracts.py)<br>[104–106](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/contracts.py#L104-L106)、[128–130](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/contracts.py#L128-L130) | — | 移除 `findings.json` 1,000 条与 `coverage-ledger.json` 10,000 单元的数组长度限制，保留数据结构校验。 |
| [`backend/dashboard.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/dashboard.py)<br>[12–100](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/dashboard.py#L12-L100)、[226–232](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/dashboard.py#L226-L232) | — | 按 JSONL 表头实际规则编号统计，取消固定 10 条、1 MiB 单行和每区间 400 行上限。保留重复、区间连续性、证据和摘要检查。导出时转义自定义编号。 |
| [`backend/threat.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/threat.py)<br>[9–13](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/threat.py#L9-L13)、[25–38](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/threat.py#L25-L38)、[54–59](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/backend/threat.py#L54-L59) | — | 读取威胁模型不再受 256 KiB 限制，草稿展示全部纳入统计的顶层目录。 |

### 前端与部署

| 文件和最终版行号 | 统计更新 4d58ae4 | 配额调整 4d43890 |
| --- | --- | --- |
| [`frontend/src/App.vue`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/App.vue)<br>[10–12](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/App.vue#L10-L12)、[75–77](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/App.vue#L75-L77)、[113–116](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/App.vue#L113-L116)、[142–146](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/App.vue#L142-L146)、[344–347](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/App.vue#L344-L347) | 任务详情轮询包括排队和运行中的审计任务。 | 移除 1 GiB 前端兜底。服务端返回 0 时不做大小拦截，仍检查空文件。 |
| [`frontend/src/AuditReport.vue`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/AuditReport.vue)<br>[3–5](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/AuditReport.vue#L3-L5)、[20–22](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/AuditReport.vue#L20-L22)、[91–94](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/AuditReport.vue#L91-L94) | 挂载运行统计组件，运行时禁止误删。示例报告和威胁模型不显示该面板。 | — |
| [`frontend/src/ImportDialog.vue`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/ImportDialog.vue)<br>[4–6](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/ImportDialog.vue#L4-L6)、[42–44](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/ImportDialog.vue#L42-L44)、[110–112](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/ImportDialog.vue#L110-L112) | — | 取消 128 MiB 兜底，按照服务端显式配置提示及校验。 |
| [`frontend/src/ImportedReport.vue`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/ImportedReport.vue)<br>[16–24](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/ImportedReport.vue#L16-L24)、[174–176](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/ImportedReport.vue#L174-L176)、[205–207](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/frontend/src/ImportedReport.vue#L205-L207) | — | 企业规范筛选与汇总读取报告中的实际编号，保留已知规则的中文名。 |
| [`deploy/codeagent/run.sh`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/deploy/codeagent/run.sh)<br>[29–43](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/deploy/codeagent/run.sh#L29-L43) | — | 不再写死 CLI 容器 2 GiB 内存、1 CPU、128 PID 或两容器日志轮转规格。继承 Docker 管理策略，传递显式配额，保留只读应用挂载与非 root 隔离。 |
| [`scripts/offline.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/scripts/offline.py)<br>[25–27](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/scripts/offline.py#L25-L27)、[139–141](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/scripts/offline.py#L139-L141) | Windows 本地运行及打包纳入 `backend/activity.py`，Linux 离线包额外纳入 `ca_bridge/telemetry.py`。 | — |
| [`scripts/package-codeagent.sh`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/scripts/package-codeagent.sh)<br>[14–18](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/scripts/package-codeagent.sh#L14-L18) | Linux 备用打包流程复制两个新增 Python 文件。 | — |

## 二、测试与文档

| 文件和最终版行号 | 统计更新 4d58ae4 | 配额调整 4d43890 |
| --- | --- | --- |
| [`README.md`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/README.md)<br>[41–77](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/README.md#L41-L77)、[84–96](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/README.md#L84-L96)、[106–121](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/README.md#L106-L121) | 运行统计操作、字段和接口。 | 新默认值、可选配置及资源影响。 |
| [`deploy/codeagent/README.md`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/deploy/codeagent/README.md)<br>[39–43](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/deploy/codeagent/README.md#L39-L43) | — | 保留期、资源继承和部署提醒。 |
| [`tests/test_activity.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_activity.py)<br>[1–154](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_activity.py#L1-L154) | 新增。时间线、午夜跨日、重复委派、隔离和手动统计。 | 超过 1 MiB 的日志记录、256 KiB 以上统计及 10,001 次委派。 |
| [`tests/test_audits.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_audits.py)<br>[39–68](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_audits.py#L39-L68) | — | 流式 TGZ、超出旧阈值的计数、单独设置配额的报错和 Git 元数据跳过。 |
| [`tests/test_codeagent.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_codeagent.py)<br>[22–32](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_codeagent.py#L22-L32)、[83–97](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_codeagent.py#L83-L97)、[110–152](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_codeagent.py#L110-L152)、[221–233](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_codeagent.py#L221-L233) | 合成会话桥接、匿名化和报告持久化。 | 13 个大单元、超过 8 MiB 总输出、长单行及长回复、并发进度与取消隔离。 |
| [`tests/test_report_import.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_report_import.py)<br>[124–129](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_report_import.py#L124-L129)、[174–177](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_report_import.py#L174-L177)、[200–229](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/test_report_import.py#L200-L229) | — | 新旧保留策略、长架构文档、超大 JSON、动态规范表头、长记录和大数组。 |
| [`tests/browser_flow.py`](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/browser_flow.py)<br>[50–66](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/browser_flow.py#L50-L66)、[87–106](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/browser_flow.py#L87-L106)、[116–118](https://github.com/f27691734/sec_agent/blob/4d43890ed5b3f3e2b522383ea727b08d36479ed9/tests/browser_flow.py#L116-L118) | 统计补录、敏感数据过滤、移动端、报告切换和清除。 | 翻页及委派记录页码重置。 |

## 三、范围与资源影响

- `deploy/offline/planner.zip`、`scripts/skill.lock`、`skills/`、`backend/sixphase.py`、`push.bat` 与 `7531f82` 相同。原生规划器包 SHA-256 为 `211b554b853e51749e3535acb048e7aa27dfdf35a9665a967778d9c29bf7398d`。Python 适配器使用原生默认分组参数，保留版本和摘要校验。未添加第三方依赖。
- 应用不再默认设置上传、解压、报告、保留期或规范审查无进展配额。服务端显式指定的 `AUDIT_UPLOAD_MIB`、`AUDIT_EXPANDED_MIB`、`AUDIT_FILE_MIB`、`AUDIT_ENTRY_LIMIT`、`AUDIT_REPORT_MIB`、`AUDIT_RETENTION_DAYS`、`REVIEW_IDLE_SECONDS` 正值仍生效，缺省或 0 表示不设这项配额。健康接口的上传和报告字节数为 0 时，前端也要按此含义处理。
- 仅处理可信包。大报告的解析、数据库写入和浏览器渲染仍需足够内存，SQLite 单条记录、文件系统、Docker、外部代理、模型上下文及服务端限额仍有效。大型报告建议使用 ZIP。旧容器不会因脚本变更自行改变资源策略，部署前先核对已有容器与主机配置。
- 继续执行路径穿越、链接和特殊文件防护，保留桥接鉴权、非 root、会话隔离、文本规范工具策略、格式纠正一次及证据校验。健康检查、连接读写、进度查询、部署自测和进程回收的保护超时仍存在，不作为正常任务的总运行预算。任务状态与导入报告仍按原业务规则校验。重启不会自动续跑未完成任务。
- 本仓库的六阶段页面仍为手动登记和已有结果导入。自动统计适用于本仓库的文本规范桥接，无法确认内网自行改写的执行流程是否沿用同一协议。请保留内网入口，先用合成任务对照结果。

## 四、合并后的验收

1. 在 Windows 根目录运行 `local.bat` 验证前端。选择一个测试项目，打开“任务详情 → 运行统计 → 导入统计”，粘贴下面两行。预期显示 1 次委派、1 个子 Agent、8 条事件、1 分钟活动时长，观测跨度为 70 秒。
2. 切换“活动时间线”和“委派记录”，重新打开任务，检查数据仍在。支持 `GET /api/audits/{id}`、`PUT /api/audits/{id}/activity` 和 `DELETE /api/audits/{id}/activity`。仅手动统计可以更新和清除。
3. 运行 `pack.bat` 后检查包中包含 `app/backend/activity.py` 和 `cli/ca_bridge/telemetry.py`。如使用 Docker，确认没有运行中的任务后再按内网部署流程升级。备份 SQLite 数据时使用一致性备份或停服后备份整个数据目录，避免漏掉 WAL。
4. 通过 `GET /api/health` 核对当前部署的 `upload_limit_bytes`、`report_limit_bytes`、`retention_days`。未设置环境覆盖时三者均为 0。验证一个原先失败的授权样本，保留错误码、失败阶段和资源统计，避免上传源码、密钥或原始会话。

```text
D01 P01 09:00:00 Explore A01
A01 ? calls 1 events 8 start 09:00:10 end 09:01:10 span 60.0 s
```

统计按首末回复估算区间重叠，无法由此推断模型同时推理的数量。页面把任务实际用时与观测跨度分开显示。
