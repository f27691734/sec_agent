# Sec Agent

在看板上选择工作方式。**CodeAgent 规范审查**按服务端规范自动检查源码文本。**六阶段审计**用于登记任务、手动记录阶段、提交与复核已有报告。**威胁建模**用于根据项目清单建立、编辑和确认模型。只有专门的 CodeAgent 入口会把分组后的源码文本交给配置的模型。三种方式均不执行上传的代码。

## Windows 直接启动、打包和推送

在 Windows x64 使用标准版 Python 3.13 和 Node.js x64 22.12+（含 npm），无需 WSL、Docker Desktop 或手工安装 Python 和 npm 依赖。进入项目根目录后按需选一条命令，脚本都能双击运行。

| 在 CMD 中执行 | 用途 |
| --- | --- |
| `local.bat` | 本机启动，访问 http://127.0.0.1:8765 ，按 Ctrl+C 停止。换端口可用 `local.bat --port 8766` |
| `pack.bat` | 生成 `work\releases\sec-agent-codeagent-版本.tar.gz` 和 SHA-256 校验文件 |
| `push.bat` | 重新打包，通过 SSH 上传到 Linux 服务器，检查、备份、升级和验证服务 |
| `push.bat --upload-only` | 重新打包并上传到服务器的 `releases/`，不重启服务 |
| `push-frontend.bat` | 只构建并更新已部署服务的前端，保持 Web 和 CodeAgent 容器运行 |

首次推送按提示填写主机、用户名和部署父目录。非默认端口等设置见 [Windows 操作说明](deploy/WINDOWS.md)。SSH 密码直接在终端输入。离线依赖和校验清单在 [deploy/offline](deploy/offline/)。上传包不包含本机数据库、SSH 设置和自定义 Skill。

## 页面链接与刷新

在浏览器中复制地址即可分享当前页面。任务行和报告标签支持右键复制链接或在新标签页打开。刷新任务页会按任务 ID 重新读取数据，运行中的任务继续轮询。直接打开任务链接后点“返回列表”会进入审计记录，从看板或筛选列表进入时则回到原页面。

| 页面 | 地址示例 |
| --- | --- |
| 审计看板、示例报告 | `/#/dashboard`、`/#/example` |
| 审计记录、运行中的任务列表 | `/#/audits`、`/#/audits?status=running` |
| 任务详情、委派记录第 2 页 | `/#/audits/<任务ID>`、`/#/audits/<任务ID>?activity=calls&page=2` |
| 报告标签 | 在任务地址后加 `/issues`、`/standards`、`/architecture` 或 `/coverage` |
| 威胁模型预览、原件 | 在任务地址后加 `/preview` 或 `/original` |

页面地址使用 `#` 路由，无需配置服务器重写。筛选条件、搜索词和展开的问题编号可能出现在链接中，分享前请检查地址。刷新前请保存编辑中的草稿。尚未上传的文件需要重新选择。

## Linux 本地启动

使用 Python 3.12 和 Node.js 22.12+。在仓库根目录执行以下命令，然后访问 http://127.0.0.1:8765 。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r backend/requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8765
```

开发时可另启 `npm --prefix frontend run dev`。开发服务器把 `/api` 请求转发到上述后端。交互式接口说明位于 `/docs`。

## 看板与记录

“审计看板”显示累计统计、拖放上传、示例报告和最近任务。深度、标准、快速均属于六阶段审计，第四个选项为威胁建模。启用桥接的服务还会显示 CodeAgent 入口。“审计记录”可按名称或状态筛选，打开任务后可继续操作。示例报告仅在浏览器内展示，不计入统计。

## CodeAgent 规范审查

1. 在已有登录目录和 CodeAgent 镜像的服务器上[启用桥接](deploy/codeagent/README.md)。页面右上角显示“CodeAgent 已就绪”表示桥接可达。内网模型是否接受登录需要用 `bash run.sh verify-agent` 或实际任务确认。
2. 选择“CodeAgent 规范审查”，上传源码包并点击“启动规范审查”。后台先解压，再用固定版本的 Cloudflare 文件规划器分组。规划器只负责选择文件和匹配规范。独立的 CLI 容器接收正文和规则，通过 `controls-v1` 协议返回 JSON。CLI 禁用工具和斜杠命令，不加载项目指令或本地 Skill。
3. 报告显示模型名、各单元判定、引用行摘要、用时和可用的 token 统计。后端校验引用路径、行号与原文短引，只在最终报告中允许人工确认。报告支持下载 JSON 和 Markdown。看板按已完成单元统计文件和行数，疑似不符合的规范计入发现数。
4. [内置示例规范](knowledge/controls.json)检查日志个人信息最小化和发布记录可追溯性。分组采用随包规划器的原生默认值。工程层不再按单元数、单元字节数或执行时长提前停止处理。不同任务可并发，实际工作线程数由 Python 的线程池决定。每个任务内部依次核对各单元。仍须为同一数据库运行单个 Web worker，以便管理本地任务状态。

## 六阶段审计

1. 上传 ZIP、TAR、TAR.GZ 或 TGZ，选择快速、标准（默认）或深度，点击“创建审计任务”。项目包只用于格式检查和摘要登记，处理后清理。档位用于标注任务及核对导入报告。
2. 点击阶段名称手动记录进度。从架构与范围到报告交付，任一阶段均处于“待提交结果”状态。六阶段核心文件 [backend/sixphase.py](backend/sixphase.py) 只有中文说明，没有扫描器或后台执行程序。
3. 点击“提交审计结果”，选择一次运行的目录、ZIP 或多份文件。请自行核对项目和版本。服务核对档位和报告结构，无法证明报告来自该源码包。相同报告重复提交保留人工确认记录，不同报告不能覆盖该任务。已有报告也可以直接点“导入报告”，无需上传项目。
4. 在报告页按判定、等级、置信度、标题、指纹或路径筛选。静态确认与待验证计入发现数，已排除与规范偏差单独统计。人工确认只更新本地决定。

| 运行文件 | 用途 |
| --- | --- |
| `findings.json` | 必选。问题数组，含静态确认、待验证和已排除三种判定 |
| `architecture.md` | 架构分析。支持目录、表格、原文和下载 |
| `standards-results.jsonl` | 按表头中的企业规范编号统计判定、偏差、复核记录和缺失事实 |
| `run-metadata.json`、`coverage-ledger.json` | 档位、范围、终态和未决单元 |
| `REPORT.md`、`FINDINGS-DETAIL.md`、`NEEDS-VALIDATION.md` | 可选原件，随 ZIP 下载 |

报告缺件、存在未决覆盖、快速审计或范围有限时，页面可能显示“部分覆盖”。统计以导入文件为准。导入成功不代表验证了源码或真实部署。

## 任务详情中的运行统计

打开审计任务，在“运行统计”里点“查看明细”。时间线按 UTC 显示每个子 Agent 的角色、首末回复、活动时长和回复事件数。切换到“委派记录”可以核对每次委派的父会话、时间、角色和子 Agent 编号。同一父会话多次委派给同一子 Agent 只计一个。未关联的委派不计入子 Agent 数。

- **自动采集**适用于经过本仓库 CodeAgent 桥接的任务。任务详情约每 3.5 秒刷新一次。CLI 容器只按当前请求返回的会话编号读取对应 JSONL，关联委派和子会话，返回匿名编号、角色和数字统计。Web 容器无需挂载登录目录。任务用时从工作线程开始处理算起，排队时间单独排除。现有文本规范审查禁用工具，正常情况下不会启动子 Agent。找不到对应会话时页面提示缺少数据。
- **手动导入**适用于六阶段登记任务和已有报告。点“导入统计”，粘贴同次运行的脱敏诊断输出，至少包含 Delegation Details 的 D 行，建议一并提供 Agent Activity 的 A 行。浏览器提取统计行后提交。可选的 Recent SubAgent Files 和 Storage 是诊断时间窗口的总数，可能包含其他任务。请自行核对任务归属，不要粘贴原始会话。更新和清除统计都不影响报告或阶段进度。

以下两行是可用的脱敏示例。委派记录按时间排列。自定义角色用 `other` 表示，未关联的子 Agent 用 `?` 表示。

```text
D01 P01 09:00:00 Explore A01
A01 ? calls 1 events 8 start 09:00:10 end 09:01:10 span 60.0 s
```

观测跨度从最早的委派或回复到最后一条记录。重叠峰值按每个子 Agent 的首末回复区间估算，包含中途等待时间。两个区间首尾相接不算重叠。只有一个时间点的记录不参与峰值计算。活动区间不能说明模型实际同时推理的数量。统计随任务保留和删除，已保存的统计随 JSON 报告导出。

### 只读查看任务耗时

在能访问内网服务的 Windows 电脑上，用任务详情页的完整地址替换占位符。命令只需 Python 标准库，可以直接读取已完成的任务，无需重新部署或重跑。

```bat
cd /d D:\secagent
python -X utf8 scripts\task_timing.py "http://服务器IP:8089/#/audits/任务ID"
```

若只能通过 Linux 服务器本机访问，将 `task_timing.py` 放到服务器上，再执行 `docker exec -i secagent-ca-web python - 任务ID < task_timing.py`。脚本仅向指定服务发起一次任务详情 GET 请求。响应在本机内存中处理，输出不含任务编号、路径、日志或报告正文。

- `created_to_start_ms` 是任务创建到开始执行的间隔，可能包括排队和准备工作。`run_elapsed_ms` 是服务记录的运行时长。
- `child_spans.union_ms` 只计算一次相互重叠的首末回复区间。`before_first_ms`、`between_ms`、`after_last_ms` 分别统计这些区间之前、之间、之后的时长。没有子会话回复时主会话仍可能在处理工作。
- 有委派时刻时，`child_spans.dispatch` 进一步拆分子会话之间的间隔。`between_pending_ms` 表示已记录委派、尚未看到对应首条回复的时段，重叠部分只计一次。`between_unattributed_ms` 是其余间隔。`longest_between_pending_ms` 是最长间隔中已有委派等待首次回复的部分。缺少时间或有多次委派的子会话记入 `excluded`。这些间隔可能包含主会话处理、工具操作或模型计算，不能直接当作排队或可节省的时间。
- `dispatch.pending_outside_spans_ms` 包含首次回复前和中间间隔内已发出委派的时间。`dispatch.unattributed_ms` 是未观测到子会话或已知待回复委派的总时长，含开头和结尾。`longest_unattributed` 列出其中最长的四段，起止偏移量都是从任务开始运行算起的毫秒数，可以对照服务端计时。
- `call_times` 只统计报告中存在的调用计时。调用可能重叠，累计值不能直接从任务总时长里扣除。首个文本事件也可能晚于模型开始推理的时间。缺失的计时显示为 `null` 或不列出。

## 威胁建模

选择“威胁建模”，上传项目包，打开模型草稿。优先读取项目根目录的 `THREAT-MODEL.md`，然后检查 `docs/threat-model.md`、`docs/security/threat-model.md`、`.security/threat-model.md` 和其他常用文件名。已有模型保留原文供对照，保存只更新工作副本。

没有模型时，服务依照文件清单生成八节 Markdown 工作稿。目录只能说明项目构成，角色、资产、信任边界等假设需负责人核实。编辑后可预览、保存草稿、确认并下载 `THREAT-MODEL.md`。并发编辑遇到版本冲突会拒绝覆盖，请保留未保存的文字。

## 接口

所有路径以 `/api` 开头。创建项目时用 `application/octet-stream` 提交文件内容，其他操作的数据格式见下表。

| 方法和路径 | 参数及结果 |
| --- | --- |
| GET /health | 可用模式、CodeAgent 的 enabled / ready / reason、阶段、文件大小和保留期 |
| POST /audits?filename=project.zip&mode=audit&profile=standard | 登记六阶段任务。profile 取 quick、standard、deep |
| POST /audits?filename=project.zip&mode=codeagent | 提交规范审查，不接受 profile。返回 202 后轮询任务详情。桥接不可用返回 503 |
| POST /audits?filename=project.zip&mode=threat | 创建模型草稿，不接受 profile |
| GET /audits 和 GET /audits/{id} | 列表和详情。详情另含 `agent_activity`、`run_started_ms`、`run_elapsed_ms`，无数据时为 null |
| PUT /audits/{id}/activity | 六阶段任务补录或覆盖脱敏统计。使用 text/plain 提交 D、A 行。返回完整任务详情 |
| DELETE /audits/{id}/activity | 清除手动导入的统计，保留任务和报告。自动统计不允许覆盖或清除 |
| PUT /audits/{id}/phase?phase=2 | 人工记录第 1 至 6 阶段 |
| POST /audits/import?target={id} | 提交 ZIP（application/zip）、JSON 数组或按文件名组织的 JSON 对象。省略 target 时独立导入 |
| PUT /audits/{id}/findings/{index}/confirmation | 按原始数组下标提交 `{"confirmed":true}` 或 `{"confirmed":false}` |
| GET /audits/{id}/architecture | 读取架构预览，缺失返回 404，超限返回 413 |
| PUT /audits/{id}/threat-model | 提交 `{"content":"# 模型","revision":1,"final":false}`。成功后使用返回的新版本号，版本过期返回 409 |
| GET /audits/{id}/report?format=md | 下载 Markdown 或 JSON，审计任务也支持 zip 原件包 |
| GET /audits/{id}/artifacts/{filename} | 下载已导入的单个审计原件 |
| DELETE /audits/{id} | 删除指定任务及原件 |

## 数据与升级

默认使用 `.audit-data/audits.sqlite3`。可通过 `AUDIT_DATA_DIR` 指定存储目录。`AUDIT_RETENTION_DAYS` 默认为 0，任务保留到手动删除。显式配置正数时从创建时间计天，排队和运行中任务不参与过期清理。启动或读取列表时清理已过期的记录，保留匿名审计计数。CodeAgent 上传包和解压目录在任务结束后清理，其他模式在请求结束时清理。CLI 可能在自己的登录目录保留会话，请按内网数据管理要求处理。服务跳过上传包中的 Git 元数据，拒绝路径穿越、特殊文件和加密条目。TAR 和 TGZ 直接流式解压。

| 可选设置 | 影响范围 |
| --- | --- |
| `AUDIT_UPLOAD_MIB` | 源码上传包大小 |
| `AUDIT_EXPANDED_MIB` | 实际解压内容总量 |
| `AUDIT_FILE_MIB` | 源码包内单个文件大小 |
| `AUDIT_ENTRY_LIMIT` | 源码包、报告 ZIP 条目数，含目录 |
| `AUDIT_REPORT_MIB` | 报告上传大小及解出的报告内容总量 |
| `REVIEW_IDLE_SECONDS` | CLI 容器内，文本规范审查连续无文本进展的超时时间 |

以上设置均为非负整数，未设置或 0 表示不设应用配额。旧部署中显式指定的正值仍生效。`GET /api/health` 的 `upload_limit_bytes` 和 `report_limit_bytes` 返回 0 时前端不拦截非空大文件。宿主机、文件系统、数据库、代理、浏览器和模型自身的限制仍生效。大型报告建议使用 ZIP 上传，以减少浏览器构建 JSON 时的内存占用。

请仅接受可信来源的项目包。应用不会自动限制资源占用或清除历史数据，部署前需检查可用内存、磁盘、inode 和日志轮转。

服务适合本机单用户使用，没有内置多用户鉴权。请勿直接暴露到公网。上传前清理凭据、个人信息和无关文件。

升级前备份数据库。首次启动会为旧表补充列，保留已导入的审计结果。已有的 CodeAgent 最终规范审查报告在保留期内恢复显示。重启时将未完成的规范审查标记为中断，需重新提交。

## 离线打包和部署

在 Linux x86_64、Python 3.12、Node.js 22.12+ 环境安装前端依赖后运行 `bash scripts/package-codeagent.sh`，产物位于 `work/releases/`。可通过 `CA_WHEELS` 指定离线依赖目录。构建网页时设置 `VITE_CODEAGENT_BUNDLE` 可在使用帮助中显示离线包下载链接。

部署与升级见 [离线部署说明](deploy/codeagent/README.md)。执行 `bash deploy/codeagent/run.sh skills-dir` 可查看本地 Skill 目录，该目录由你管理，不会自动加载或打包。

## 联调测试

先按上文构建前端。浏览器测试使用临时数据库、模拟报告和本地 HTTP 服务。

```sh
python -m pip install httpx playwright
python -m unittest discover -s tests -v
node --test frontend/tests/*.test.js
python -m playwright install chromium
PYTHONPATH=. python tests/browser_flow.py
```

已安装 Chromium 的环境可设置 `CHROMIUM_BIN` 为可执行文件绝对路径，跳过浏览器安装。
