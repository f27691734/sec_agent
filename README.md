# Sec Agent V1.0

内网 CodeAgent 用户请先看 [Linux 离线部署与验收](deploy/codeagent/README.md)。`AUDIT_RUNTIME=codeagent` 使用独立登录目录和禁用工具的文本桥接，默认使用 `controls` 企业规范审查，也可启用 `standards` 逐行自查。启动检查、真实模型测试和 Web 验收分别由 `check`、`smoke`、`verify` 完成。

## 启用 sn0w1e 企业规范自查

先按下文配置 OpenCode，或使用更新后的 CodeAgent 离线包。启动前设置工作流，重启服务后通过 `GET /api/health` 确认 `ready` 为真且 `mode` 为 `standards`。未设置时保留原有模式。

```bash
export AUDIT_WORKFLOW_MODE=standards
# OpenCode 示例，沿用已设置的供应商配置、模型和 CLI
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8765
```

页面上直接上传项目归档。程序也可以使用原有接口。将下面的文件名换成自己的归档，后续命令使用上传返回的任务 ID。

```bash
base=http://127.0.0.1:8765
job=$(curl -fsS -H 'Content-Type: application/octet-stream' \
  --data-binary @project.zip "$base/api/audits?filename=project.zip" | \
  python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -fsS "$base/api/audits/$job"
# 报告生成后下载
curl -fsS "$base/api/audits/$job/report?format=json" -o audit.json
curl -fsS "$base/api/audits/$job/report?format=md" -o audit.md
```

### 检查范围与判定

服务端固定使用 [sn0w1e_skill 16b7c53](https://github.com/f27691734/sn0w1e_skill/tree/16b7c530eba29db290328b6752ad70491d7d84bd/skills/security-audit) 的 `SECURITY-STANDARDS.md` 和 `standards-coverage.cjs`。文件随项目分发，任务执行前校验摘要，依赖原有 `./scripts/setup-upstream.sh` 安装的文件读取组件。上传包和本地 `skills/` 无法修改检查规则。此模式专用 SC-ORG-01 到 SC-ORG-10，不叠加 `knowledge/controls.json` 或 `AUDIT_CONTROLS_FILE`。如需同时落实额外内网规范，需另行运行原模式。

- 每个非空 UTF-8 文本按最多 400 个物理行划分，每段核对全部十条。包括配置、测试、注释和文档。无法读取、含 NUL、非 UTF-8 或超过 16 MiB 的文件保留覆盖缺口。没有可检查文本时任务失败。
- OpenCode 继续使用已固定的 Cloudflare Guidance 工具，CodeAgent 继续使用禁用工具的文本桥接。模型只收到当前行段和规范。跨文件调用或运行配置不明确时应判证据不足。服务不执行上传程序，不运行六阶段审计。
- 发现偏差或证据不足时，另开会话复查相关规则，不提供首轮结论。仅当判定和引用行一致时记录复核通过。复核失败或分歧会保留初判并标记缺口。复核仍由同一模型服务完成，不能替代人工判断。
- 服务在模型请求前遮蔽常见凭据赋值、私钥块、邮箱和手机号等。模式匹配有漏识别风险，请只向受信任的内网模型提交获准处理的代码。报告使用预设说明、规范名称、位置和脱敏行的 SHA-256，丢弃模型原文与引文。偏差不分漏洞等级。

### 读取进度和结果

任务的 `stage` 显示当前阶段。生成清单后可读取 `report.processed_units`、`planned_units` 和 `pending_units`。处理结束看 `status` 与 `report.is_final`。阶段性结果会更新，可能被中断。最终报告的 `standards` 提供以下统计。

| 字段 | 含义 |
| --- | --- |
| `checks` / `completed_checks` / `pending` | 计划、已收到有效判定和未完成的规则检查数 |
| `completed_lines` / `lines` | 所有规则均有有效判定的行数和规划总行数 |
| `deviations` / `uncertain` | 偏差位置数、证据不足的规则判定数 |
| `complete` | 行段与复核记录是否完整，仍可能有偏差或证据不足 |

`report.gaps` 给出覆盖缺口。缺少判定、引用无效、复核分歧或超预算都会造成部分覆盖。显式证据不足也会将任务标为 `partial`。看板仅计入全部行段都有效返回且需要的复核已通过的文件和物理行。规范偏差按行段和规范编号归组，可在原页面逐项确认。

默认沿用 12 个行段和 900 秒预算。较大项目可按模型容量和成本调整环境变量 `AUDIT_STANDARDS_MAX_BLOCKS`（1 到 1000）及 `AUDIT_STANDARDS_TIMEOUT_SECONDS`（1 到 86400）。每次提交模型的 JSON 上限为 61,000 UTF-8 字节。未处理行段在最终报告中计入 `skipped_units` 和 `standards.pending`。

## 本地 Skill 目录

项目根目录的 `skills/` 留给你管理。可以按 `skills/<名称>/` 放置文件，内部结构由你决定。除占位用的 `.gitkeep`，这里的内容默认不进入 Git 或离线包。服务不读取、修改或执行这些文件。包内固定版本的 Cloudflare 组件与此目录分开存放，现有任务流程保持不变。

源码目录下执行 `bash deploy/codeagent/run.sh skills-dir` 可创建并查看预留目录。离线部署时用 `bash run.sh skills-dir`，默认使用与解压目录同级的 `skills/`。两者都支持用绝对路径 `SEC_AGENT_SKILLS_DIR` 指定其他位置。

## OpenCode 部署

OpenCode 使用 Guidance 模式加载固定版本的原版 `security-audit`，只核对当前源码单元已选中的企业规范。默认示例规范涉及日志中的个人信息最小化和发布记录可追溯性。新增规范可以单独保存在内网。

CodeAgent 沿用 `1cbbe89` 的文本桥接和 `controls` 模式。Cloudflare 负责规划文件和匹配规范编号。任务内保留原始 Skill 文件，CodeAgent 接收规范和带行号的源码文本。

两种运行方式均不启动 Six-phase Audit。旧的六阶段配置无法提交新任务，已保存的历史报告仍可下载。

## 默认模式审查引擎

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

多单元任务返回首个有效结果后，页面和下载接口即可查看阶段性报告。服务端按单元覆盖保存最新报告。每条疑似不符合项包含单元编号、规范编号、源码位置及 `review_status: pending_manual_review`。默认模式不生成 PoC、不执行上传的程序、不进行独立验证。源码引用匹配只用于检查数据一致性。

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
| `GET /api/audits` | 查看最近的审计任务 |
| `GET /api/audits/{id}` | 查询进度与结构化结果 |
| `PUT /api/audits/{id}/findings/{index}/confirmation` | 按最终报告中从 0 开始的原始索引保存人工决定，传入 `{"confirmed":true}` 或 `{"confirmed":false}`，重复提交不重复计数 |
| `GET /api/audits/{id}/report?format=md` | 下载 Markdown 或 JSON，格式可用 `md` 或 `json` |

支持 ZIP、TAR、TAR.GZ、TGZ。默认上传限 1024 MiB、单文件限 32 MiB、解压限 4096 MiB 和 100,000 个条目，可通过 AUDIT_UPLOAD_MIB、AUDIT_FILE_MIB、AUDIT_EXPANDED_MIB、AUDIT_ENTRY_LIMIT 调整。默认模式每任务最多审查 12 个单元，时限 15 分钟。配置 `AUDIT_DATA_DIR` 可更改 SQLite 和临时任务目录。任务结束后清理源码与私有 Agent 目录，结果保留 7 天。服务重启会中断执行，中断的任务不支持自动续跑，也不会将中断任务标为完成。
