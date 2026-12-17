# Sec Agent

在原有审计看板上选择两种业务之一。**六阶段审计**用于登记任务、手动记录阶段、提交与复核已有报告。**威胁建模**用于根据项目清单建立、编辑和确认模型。两者都不运行上传的源码，也不调用外部模型。

## Windows 直接启动、打包和推送

在 Windows x64 使用标准版 Python 3.13 和 Node.js x64 22.12+（含 npm），无需 WSL、Docker Desktop 或手工安装 Python 和 npm 依赖。进入项目根目录后按需选一条命令，三个脚本都能双击运行。

| 在 CMD 中执行 | 用途 |
| --- | --- |
| `local.bat` | 本机启动，访问 http://127.0.0.1:8765 ，按 Ctrl+C 停止。换端口可用 `local.bat --port 8766` |
| `pack.bat` | 生成 `work\releases\sec-agent-codeagent-版本.tar.gz` 和 SHA-256 校验文件 |
| `push.bat` | 重新打包，通过 SSH 上传到 Linux 服务器，检查、备份、升级和验证服务 |
| `push.bat --upload-only` | 重新打包并上传到服务器的 `releases/`，不重启服务 |

首次推送按提示填写主机、用户名和部署父目录。非默认端口等设置见 [Windows 操作说明](deploy/WINDOWS.md)。SSH 密码直接在终端输入。离线依赖和校验清单在 [deploy/offline](deploy/offline/)。三个命令不包含本机数据库、SSH 设置和自定义 Skill。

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

“审计看板”显示累计统计、拖放上传、示例报告和最近任务。深度、标准、快速均属于六阶段审计，第四个选项为威胁建模。“审计记录”可按名称或状态筛选，打开任务后可继续操作。示例报告仅在浏览器内展示，不计入统计。

## 六阶段审计

1. 上传 ZIP、TAR、TAR.GZ 或 TGZ，选择快速、标准（默认）或深度，点击“创建审计任务”。项目包只用于格式检查和摘要登记，处理后清理。档位用于标注任务及核对导入报告。
2. 点击阶段名称手动记录进度。从架构与范围到报告交付，任一阶段均处于“待提交结果”状态。六阶段核心文件 [backend/sixphase.py](backend/sixphase.py) 只有中文说明，没有扫描器或后台执行程序。
3. 点击“提交审计结果”，选择一次运行的目录、ZIP 或多份文件。请自行核对项目和版本。服务核对档位和报告结构，无法证明报告来自该源码包。相同报告重复提交保留人工确认记录，不同报告不能覆盖该任务。已有报告也可以直接点“导入报告”，无需上传项目。
4. 在报告页按判定、等级、置信度、标题、指纹或路径筛选。静态确认与待验证计入发现数，已排除与规范偏差单独统计。人工确认只更新本地决定。

| 运行文件 | 用途 |
| --- | --- |
| `findings.json` | 必选。问题数组，含静态确认、待验证和已排除三种判定 |
| `architecture.md` | 架构分析。支持目录、表格、原文和下载，超过 256 KiB 仅下载 |
| `standards-results.jsonl` | 十条企业规范的判定、偏差、复核记录和缺失事实 |
| `run-metadata.json`、`coverage-ledger.json` | 档位、范围、终态和未决单元 |
| `REPORT.md`、`FINDINGS-DETAIL.md`、`NEEDS-VALIDATION.md` | 可选原件，随 ZIP 下载 |

报告缺件、存在未决覆盖、快速审计或范围有限时，页面可能显示“部分覆盖”。统计以导入文件为准。导入成功不代表验证了源码或真实部署。

## 威胁建模

选择“威胁建模”，上传项目包，打开模型草稿。优先读取项目根目录的 `THREAT-MODEL.md`，然后检查 `docs/threat-model.md`、`docs/security/threat-model.md`、`.security/threat-model.md` 和其他常用文件名。已有模型保留原文供对照，保存只更新工作副本。

没有模型时，服务依照文件清单生成八节 Markdown 工作稿。目录只能说明项目构成，角色、资产、信任边界等假设需负责人核实。编辑后可预览、保存草稿、确认并下载 `THREAT-MODEL.md`。并发编辑遇到版本冲突会拒绝覆盖，请保留未保存的文字。

## 接口

所有路径以 `/api` 开头。创建项目时用 `application/octet-stream` 提交文件内容，其他写操作按下表使用 JSON 或查询参数。

| 方法和路径 | 参数及结果 |
| --- | --- |
| GET /health | 两种模式、阶段、文件大小和保留期 |
| POST /audits?filename=project.zip&mode=audit&profile=standard | 登记六阶段任务。profile 取 quick、standard、deep |
| POST /audits?filename=project.zip&mode=threat | 创建模型草稿，不接受 profile |
| GET /audits 和 GET /audits/{id} | 列表和详情，含任务状态及已保存的报告 |
| PUT /audits/{id}/phase?phase=2 | 人工记录第 1 至 6 阶段 |
| POST /audits/import?target={id} | 提交 ZIP（application/zip）、JSON 数组或按文件名组织的 JSON 对象。省略 target 时独立导入 |
| PUT /audits/{id}/findings/{index}/confirmation | 按原始数组下标提交 `{"confirmed":true}` 或 `{"confirmed":false}` |
| GET /audits/{id}/architecture | 读取架构预览，缺失返回 404，超限返回 413 |
| PUT /audits/{id}/threat-model | 提交 `{"content":"# 模型","revision":1,"final":false}`。成功后使用返回的新版本号，版本过期返回 409 |
| GET /audits/{id}/report?format=md | 下载 Markdown 或 JSON，审计任务也支持 zip 原件包 |
| GET /audits/{id}/artifacts/{filename} | 下载已导入的单个审计原件 |
| DELETE /audits/{id} | 删除指定任务及原件 |

## 数据与升级

默认使用 `.audit-data/audits.sqlite3`。可通过 `AUDIT_DATA_DIR` 指定存储目录。`AUDIT_RETENTION_DAYS` 默认 7 天，从创建任务起算，设为 0 可保留到手动删除。启动或读取列表时清理到期记录，保留匿名审计计数。上传包和解压目录仅在请求期间临时使用。配置 `AUDIT_UPLOAD_MIB`、`AUDIT_EXPANDED_MIB`、`AUDIT_FILE_MIB` 和 `AUDIT_ENTRY_LIMIT` 可调整文件保护阈值。

服务适合本机单用户使用，没有内置多用户鉴权。请勿直接暴露到公网。上传前清理凭据、个人信息和无关文件。

升级前备份数据库。首次启动会为旧表补充列，保留已导入的审计结果。旧版独立规范审查记录仍在旧库中，但不出现在审计记录中。旧模型桥接、独立评测和示例规则已移除。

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
