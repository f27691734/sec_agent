# Sec Agent V1.0

内网 CodeAgent 用户请先看 [Linux 离线部署与验收](deploy/codeagent/README.md)。`AUDIT_RUNTIME=codeagent` 使用独立登录目录和禁用工具的文本桥接，仅支持 `controls` 企业规范审查。上游组件负责文件规划与规范匹配。启动检查、真实模型测试和 Web 验收分别由 `check`、`smoke`、`verify` 完成。

## 查看 sn0w1e_skill 的运行结果

在“最近审计”或“审计记录”点击“导入报告”，选择一次运行的目录（如 `run-1`）、该目录的 ZIP 或多个文件。目录选择只提交当前层的八种约定产物，忽略源码、日志和子目录。必须包含 `findings.json`。导入仅解析已有结果，不依赖模型服务。

- **安全问题**支持按判定、严重等级、置信度、标题、指纹和路径筛选。人工确认与原始静态结论分别记录。
- **架构分析**显示 `architecture.md` 的目录、表格和原文。文档可下载，超过 256 KiB 时仅提供下载。预览不加载图片和外部链接，也不执行 HTML。
- **企业规范**读取 `standards-results.jsonl`，支持按 SC-ORG 编号查看偏差、缺失事实和复核记录。页面只能确认报告中记录了不同的复核人，无法验证复核行为本身。
- **覆盖与原件**显示 `run-metadata.json`、`coverage-ledger.json` 中的运行范围和未决项。可一并导入 `REPORT.md`、`FINDINGS-DETAIL.md`、`NEEDS-VALIDATION.md`。缺少记录会标注覆盖限制。

源码包上传仍走现有规范审查，所选档位仅作为任务元数据。完成后显示根据规划路径统计的项目结构概览，可下载 `project-structure.md`。它不包含外部 Skill 才能提供的业务架构和信任边界分析。

## 本地 Skill 目录

项目根目录的 `skills/` 留给你管理。可以按 `skills/<名称>/` 放置文件，内部结构由你决定。除占位用的 `.gitkeep`，这里的内容默认不进入 Git 或离线包。服务不读取、修改或执行这些文件。包内固定版本的 Cloudflare 组件与此目录分开存放，现有任务流程保持不变。

源码目录下执行 `bash deploy/codeagent/run.sh skills-dir` 可创建并查看预留目录。离线部署时用 `bash run.sh skills-dir`，默认使用与解压目录同级的 `skills/`。两者都支持用绝对路径 `SEC_AGENT_SKILLS_DIR` 指定其他位置。

## OpenCode 部署

OpenCode 使用 Guidance 模式加载固定版本的原版 `security-audit`，只核对当前源码单元已选中的企业规范。默认示例规范涉及日志中的个人信息最小化和发布记录可追溯性。新增规范可以单独保存在内网。

CodeAgent 沿用 `1cbbe89` 的文本桥接和 `controls` 模式。Cloudflare 负责规划文件和匹配规范编号。任务内保留原始 Skill 文件，CodeAgent 接收规范和带行号的源码文本。

两种运行方式均不启动 Six-phase Audit。旧的六阶段配置无法提交新任务，已保存的历史报告仍可下载。

## 审查引擎

1. `backend/skill.py` 将未修改的技能复制到任务私有的 `config/opencode/skills/security-audit/`，按 `scripts/skill.lock` 校验整个目录。任务使用同一份快照规划和调用技能。[上游固定版本](https://github.com/cloudflare/security-audit-skill/tree/512c2791ffe1cbef03f9bef93b028b100f1c9e4d)
2. 上游 `unit-review/plan-units.cjs` 划分文件，原生 `org-context.cjs` 按 Signals 选择规范编号。Python 从服务端规范快照取回完整要求和例外条件。只有规划器标识为 code 的源码进入模型输入。上传包中的指令、技能和组织配置没有配置权限。
3. `backend/agent.py` 在源码目录之外启动 OpenCode。只有 `skill(security-audit)` 工具获准使用。每个单元用独立会话读取技能，后端检查 CLI 事件中的技能名、目录、正文和正常结束状态。模型跳过工具、返回截断内容或执行失败时，该单元记录为失败。
4. `backend/contracts.py` 校验规范编号、结论和源码引用。`VIOLATION` 和 `COMPLIANT` 需要提供文件、行号及匹配该行的非敏感文字。结果保留行摘要并丢弃引文。该校验只能证明文字匹配，语义判断仍需人工复核。
5. `backend/review.py` 汇总单元、判定、用时和覆盖缺口。JSON 保存技能与规范集摘要。Markdown 和页面显示结论、引用位置和审查范围。

### 状态说明

| 判定 | 含义 |
| --- | --- |
| VIOLATION | 模型认为可能不符合规范，待人工确认 |
| COMPLIANT | 所提供的证据支持符合规范 |
| INSUFFICIENT_EVIDENCE | 证据不足、引用不一致或模型漏答 |
| NOT_APPLICABLE | 当前单元不适用 |

每条规范每个单元产生一个判定，可附多个位置。已完成单元表示收到了该单元全部有效判定，允许显式声明证据不足。任务出现证据不足、校验失败、单元跳过或超时时显示部分覆盖。全部单元执行失败时任务失败。规划器筛除的第三方目录、测试文件和非源码等单独统计。未出现不符合项的结果只代表本轮检查范围。

### 查看阶段性结果

多单元任务返回首个有效结果后，页面和下载接口即可查看阶段性报告。服务端按单元覆盖保存最新报告。每条疑似不符合项包含单元编号、规范编号、源码位置及 `review_status: pending_manual_review`。工作流不生成 PoC、不执行上传的程序、不进行独立验证。源码引用匹配只用于检查数据一致性。

- `is_final: false` 表示阶段性结果。`pending_units` 是该次保存时尚未处理完的单元数，覆盖范围的分母始终为全部规划单元。
- `is_final: true` 表示任务已经结束。还需查看任务状态、`gaps` 和证据不足项，判断实际覆盖范围。
- 服务重启会中断正在执行的任务。已保存的阶段性结果仍可查看和下载，未完成部分不会自动续跑。

## 审计看板

首页默认使用暖白主题，可在右上角切换深浅色，浏览器会记住选择。页面遵循系统的减少动效设置。最近审计显示 5 条任务，审计记录可按包名、状态筛选最近 30 条。看板统计覆盖数据库内全部已累计任务。

| 指标 | 累计规则 |
| --- | --- |
| 累计扫描文件 | 按最终报告的已审文件数累计，同一文件在不同任务中复扫分别计数 |
| 累计代码行数 | 只计算已审文件的物理行，包含注释和空行。末尾换行符不产生额外一行 |
| 发现问题 | 累计最终报告的问题条目数，包含待确认和已确认的问题。旧版只读产物按原问题列表计数 |
| 已确认问题 | 在报告中展开一项，点击“确认为问题”计入。点击“撤销确认”恢复待确认，发现数不变 |

仅计入已完成和部分覆盖的最终报告，阶段性结果、失败任务和示例不计。确认状态同步到看板和 JSON、Markdown 导出。报告保留 7 天，过期后无法再修改确认状态。SQLite 的 `audit_counts` 表长期保留任务 ID 和统计数字，不含文件名、源码或问题详情。

首次启动会从仍保存在原数据库中的最终报告补算统计。已删除的任务无法补算。旧报告缺失的行数不参与求和，页面会标明缺失范围。若所有已审文件均缺少行数，行数显示为“—”。

## 在内网配置

需要 Python 3.11+、Node.js 22+、npm、Git 和支持原生 skill 工具的 OpenCode CLI。已用 OpenCode 1.19.6 验证事件协议。

```bash
./scripts/setup-upstream.sh
python -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
```

离线环境可从内部镜像或已准备的副本提供依赖。将完整的上游 `skills/security-audit/` 放入 `work/upstream/skills/security-audit/` 后可直接启动。保留原始字节和目录结构，校验摘要包括文件名、换行和内容。

服务端以 `AUDIT_OPENCODE_PROVIDER_CONFIG` 指向可信的内网供应商 JSON 文件。下面是 OpenAI 兼容接口示例，请将地址和模型 ID 换成内网实际值。

```json
{
  "internal": {
    "name": "Internal",
    "npm": "@ai-sdk/openai-compatible",
    "options": {
      "baseURL": "http://127.0.0.1:9000/v1",
      "apiKey": "{env:AUDIT_MODEL_KEY}"
    },
    "models": {
      "review-model": { "name": "Review model" }
    }
  }
}
```

```bash
export AUDIT_OPENCODE_PROVIDER_CONFIG=/etc/sec-agent/provider.json
export AUDIT_OPENCODE_MODEL=internal/review-model
export AUDIT_OPENCODE_BIN=/usr/local/bin/opencode
# 通过内网密钥管理服务向进程注入 AUDIT_MODEL_KEY
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8765
```

访问 `http://127.0.0.1:8765`。独立前端开发时，`npm --prefix frontend run dev` 通过 Vite 将 `/api` 转发至 8765。可用 `AUDIT_API_ORIGIN` 调整目标地址。

模型会接收源码、规范和技能正文。请在内网部署所有进程并在网络层限制出站目的地。后端只启用选中的供应商，要求配置文件明确提供 `options.baseURL` 和模型。地址由部署方指定。相同模型负责主会话与辅助请求。接口面向单用户、单进程，通过本机或内网认证代理访问。

内网 CodeAgent 使用 `-p --output-format stream-json`，与 OpenCode 的原生工具事件协议不同。请按独立的 CodeAgent 部署手册配置。

## 增加自己的规范

内置规范在 `knowledge/controls.json`。用 `AUDIT_CONTROLS_FILE` 指向额外的 UTF-8 JSON 数组，例如 `/etc/sec-agent/controls.json`。在每次启动审查任务时读取快照。额外规范编号必须唯一。

```json
[
  {
    "id": "EXPORT-01",
    "title": "导出记录标注数据用途",
    "requirement": "正式的数据导出审计记录应包含用途说明。",
    "exceptions": "界面预览除外。统一组件行为未知时标记证据不足。",
    "signals": ["export", "archive"],
    "severity": "low"
  }
]
```

- `id` 以大写英文字母开头，可包含大写字母、数字、下划线和短横线。
- `signals` 省略或为空时，规范适用于全部单元。否则由上游根据源码词项选择，编号写入单元的 `control_ids`。上游对每单元选中主题有 2 KB 预算，查看报告了解实际入选范围。
- `severity` 由规范作者确定，取值为 `critical`、`high`、`medium`、`low`。
- `knowledge/local*.json` 已被 Git 忽略。企业资料保存在内网部署环境。

## 验证与评测

```bash
.venv/bin/pip install httpx
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m benchmark
```

单元测试使用合成数据。检测到 CLI 时，原生集成测试会启动仅监听本机的模拟模型，检查工具权限、原版技能加载和真实 JSON 事件。该测试验证集成协议。

`python -m benchmark` 使用已配置的模型，检查 `benchmark/cases.json` 中的四个合成案例。判定有偏差时返回非零退出码。四个案例用于回归检查，产品质量需要用独立标注的样本评估。

在内网可以用 `python -m benchmark --cases /etc/sec-agent/cases.json` 指定自有样本。每个样本对应一个源文件和一条已配置的规范。评测时只将文件名和源码送入审查流程，样本编号与预期判定留在评测端。以下示例配合上面的 EXPORT-01 规范使用。

```json
[
  {
    "case": "export-with-purpose",
    "control_id": "EXPORT-01",
    "expected": "COMPLIANT",
    "filename": "record.py",
    "source": "def export_record(purpose):\n    return {'purpose': purpose}\n"
  }
]
```

建议为每条新增规范保留符合、不符合、例外和缺上下文的合成样本。修改规范前后使用相同模型与相同样本集，通过 `cases_sha256` 核对样本版本。输出包含逐例判定、耗时中位数及 `by_control` 分项统计。误报指符合或不适用被判为不符合，漏判指不符合被判为符合或不适用。另列证据不足、未选中和无效结果的次数。证据不足次数含正确判为证据不足的样本。评测过程中更换规范集会中止本轮，避免混用多个版本。

## 接口与运行边界

| 方法和路径 | 用途 |
| --- | --- |
| `GET /api/health` | 查看安装与配置状态，实际加载结果见单元回执 |
| `GET /api/dashboard` | 返回累计文件数、代码行数、发现数、确认数和未记录行数的文件数 |
| `POST /api/audits?filename=package.zip` | 使用 `application/octet-stream` 上传归档，返回任务 ID |
| `POST /api/audits/import` | 导入单次运行的 ZIP 或 JSON 文件映射，相同文件内容在保留期内去重 |
| `GET /api/audits/{id}/architecture` | 返回 Markdown 预览（format、content），缺失返回 404，超限返回 413 |
| `GET /api/audits/{id}/artifacts/{filename}` | 下载该任务的指定原件，规范审查可下载 project-structure.md |
| `GET /api/audits` | 查看最近的审计任务 |
| `GET /api/audits/{id}` | 查询进度与结构化结果 |
| `PUT /api/audits/{id}/findings/{index}/confirmation` | 按最终报告中从 0 开始的原始索引保存人工决定，传入 `{"confirmed":true}` 或 `{"confirmed":false}`，重复提交不重复计数 |
| `GET /api/audits/{id}/report?format=md` | 下载 Markdown 或 JSON，格式可用 `md` 或 `json` |

支持 ZIP、TAR、TAR.GZ、TGZ。默认上传限 1024 MiB、单文件限 32 MiB、解压限 4096 MiB 和 100,000 个条目，可通过 AUDIT_UPLOAD_MIB、AUDIT_FILE_MIB、AUDIT_EXPANDED_MIB、AUDIT_ENTRY_LIMIT 调整。Six-phase 没有旧规范模式的 12 单元和 15 分钟截止限制，运行成本随源码范围和模型决策变化。旧 guidance 模式仍有这些预算。配置 `AUDIT_DATA_DIR` 可更改 SQLite 和临时任务目录。任务结束后清理源码与私有 Agent 目录，结果保留 7 天。服务重启会中断执行，当前六阶段会话不支持自动续跑，也不会将中断任务标为完成。
